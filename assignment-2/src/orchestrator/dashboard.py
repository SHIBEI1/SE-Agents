"""Local execution dashboard."""
import argparse
import hashlib
import html
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from .agent import ModelRequestError, request_json
from .agent_executor import execute_agent, generate_trial
from .engine import Orchestrator, TaskStatus
from .executor import execute
from .plan import PlanError, compare_plans, load_plan, validate_plan
from .verification import verify_trial

RETEST_VERDICTS = {"untested": "未测试／仅讨论", "passed": "通过", "failed": "发现问题"}


def serve(plan_path, db_path, port=8510, *, show_summary=False):
    plan = load_plan(plan_path)
    db_path = Path(db_path).resolve()
    engine = Orchestrator(plan, db_path, recover_running=True)
    artifacts = db_path.parent / (db_path.name + ".artifacts")

    dependencies = {dep for task in plan["tasks"] for dep in task["depends_on"]}
    final_reviews = [
        task["id"] for task in plan["tasks"]
        if task["type"] == "human" and task["id"] not in dependencies
    ]
    project_review = final_reviews[0] if len(final_reviews) == 1 else None

    operation_lock = Lock()
    execution_lock = Lock()
    execution_notes: list[str] = []

    def background_run(runner, task):
        try:
            runner(engine, task, artifacts)
        except (PlanError, OSError) as exc:
            execution_notes.append(f"{task['id']}：{exc}")
        except Exception as exc:  # noqa: BLE001 - failure must be visible in the board
            execution_notes.append(f"{task['id']}：执行器异常 {type(exc).__name__}: {exc}")
            try:
                record = engine.records[task["id"]]
                if record.status == TaskStatus.RUNNING:
                    engine.fail(task["id"], f"执行器异常：{exc}")
            except Exception:
                pass
        finally:
            del execution_notes[:-5]
            execution_lock.release()

    trial_db = db_path.with_name(db_path.name + ".trial.sqlite3")
    trial_root = trial_db.with_name(trial_db.name + ".artifacts")
    trial_engine = None
    if trial_db.exists():
        trial_engine = Orchestrator(plan, trial_db, trial=True, recover_running=True)
    trial_message = ""

    def background_trial():
        nonlocal trial_message
        try:
            records = generate_trial(trial_engine, plan, trial_root)
            count = sum(record.status == TaskStatus.ARTIFACT_VERIFIED for record in records.values())
            summary = verify_trial(trial_engine, trial_root)
            trial_message = f"试跑结束，{count} 项文件已核对。{summary}。未人工签收。"
        except (ValueError, OSError, sqlite3.Error) as exc:
            trial_message = f"试跑停止：{exc}"
        finally:
            execution_lock.release()

    revision_status = ""

    def generate_revision(task_id, feedback):
        nonlocal revision_status
        try:
            revised = request_json(
                "按已确认的修改意见更新任务编排。返回完整任务计划 JSON，保留原需求、"
                "既有任务编号和产物归属，只调整必要的任务与依赖。"
                "给出实现任务、验收任务及其依赖。不要返回源码。\n"
                + json.dumps({"原任务计划": plan, "修改意见": feedback}, ensure_ascii=False)
            )
            if not isinstance(revised, dict):
                raise PlanError("新版计划必须是 JSON 对象")
            revised.pop("confirmed_by", None)
            revised["change_request"] = feedback
            revised["specification"] = plan.get("specification", "")
            validate_plan(revised)
            missing_requirements = set(plan["requirement_ids"]) - set(revised["requirement_ids"])
            missing_tasks = {t["id"] for t in plan["tasks"]} - {t["id"] for t in revised["tasks"]}
            if missing_requirements or missing_tasks:
                missing = "、".join(sorted(missing_requirements | missing_tasks))
                raise PlanError(f"新版计划遗漏原有需求或任务节点：{missing}")
            destination = db_path.with_name(f"{db_path.stem}-revision-{uuid4().hex[:12]}.json")
            with destination.open("x", encoding="utf-8") as output:
                json.dump(revised, output, ensure_ascii=False, indent=2)
            revision_status = f"新版计划草案已生成，请先预览：{destination}"
            engine.record_retest(task_id, "untested", feedback, revision_status)
        except (ModelRequestError, ValueError, OSError, sqlite3.Error) as exc:
            revision_status = f"新版计划生成失败：{exc}"
        finally:
            execution_lock.release()

    def revision_preview(filename):
        drafts = {path.name: path for path in db_path.parent.glob(f"{db_path.stem}-revision-*.json") if not path.name.endswith(".review.json")}
        path = drafts.get(filename)
        if path is None:
            raise PlanError("找不到该计划草案")
        raw = path.read_bytes()
        draft = json.loads(raw)
        validate_plan(draft)
        digest = hashlib.sha256(raw).hexdigest()
        return path, draft, digest

    def run_revision_trial(path, draft):
        nonlocal revision_status
        try:
            # One isolated checkpoint database per reviewed revision.
            version = Orchestrator._signature(draft)[:16]
            trial_db = path.with_name(f"{path.stem}-trial-{version}.sqlite3")
            trial_root = trial_db.with_name(trial_db.name + ".artifacts")
            trial_plan = dict(draft)
            specification = draft.get("specification") or plan.get("specification") or ""
            trial_plan["specification"] = (
                specification if isinstance(specification, str)
                else json.dumps(specification, ensure_ascii=False)
            )
            if not trial_plan["specification"].strip():
                raise PlanError("缺少产品规格，无法试跑")
            trial = Orchestrator(trial_plan, trial_db, trial=True, recover_running=True)
            records = generate_trial(trial, trial_plan, trial_root)
            completed = sum(r.status == TaskStatus.ARTIFACT_VERIFIED for r in records.values())
            summary = verify_trial(trial, trial_root)
            revision_status = f"试跑结束，{completed} 项文件已校验，{summary}。未人工签收。"
        except (ModelRequestError, ValueError, OSError, sqlite3.Error) as exc:
            revision_status = f"试跑停止：{exc}"
        finally:
            execution_lock.release()

    class Handler(BaseHTTPRequestHandler):
        def page(self, message="", retest_task="", revision=""):
            rows = []
            project_dialog = ""
            retests = {}
            for event in engine.events():
                if event["event"] == "manual_retest":
                    retests.setdefault(event["task_id"], []).append(json.loads(event["detail"]))
            statuses = {"ready": "可执行", "blocked": "等待依赖", "running": "执行中",
                        "awaiting_acceptance": "待验收", "done": "已完成",
                        "failed": "失败或退回", "paused": "已暂停"}
            labels = {"agent-run": "开始执行", "run": "运行示例", "accept": "验收通过",
                      "reject": "退回修改", "retry": "准备重试", "resume": "恢复任务",
                      "pause": "暂停", "start": "开始人工任务", "submit": "提交人工结果"}
            for task in plan["tasks"]:
                record = engine.records[task["id"]]
                acceptance = "<br><small>验收：" + html.escape(
                    "；".join(task.get("acceptance", []))
                ) + "</small>"
                fields = [task["id"], task["name"], ", ".join(task["depends_on"]),
                          statuses[record.status.value], str(record.attempts),
                          record.result or ""]
                cells = "".join("<td>" + html.escape(value) + "</td>" for value in fields)
                cells = cells.replace(
                    "<td>" + html.escape(task["name"]) + "</td>",
                    "<td>" + html.escape(task["name"]) + acceptance + "</td>",
                    1,
                )
                if task["type"] == "human" and record.status.value == "ready":
                    actions = ["start", "pause"]
                elif task["type"] == "human" and record.status.value == "running":
                    actions = ["submit", "pause"]
                else:
                    actions = {
                        "ready": ["agent-run"],
                        "running": ["pause"],
                        "awaiting_acceptance": ["accept", "reject"],
                        "failed": ["retry"],
                        "paused": ["resume"],
                    }.get(record.status.value, [])
                if record.status.value in {"ready", "blocked", "failed"} and "pause" not in actions:
                    actions.append("pause")
                buttons = "".join(f'<button name="action" value="{action}">{labels[action]}</button>'
                                  for action in actions)
                inputs = ""
                if any(action in {"accept", "reject", "resume"} for action in actions):
                    inputs += '<input name="reviewer" placeholder="你的姓名">'
                if any(action in {"accept", "reject", "submit", "pause"} for action in actions):
                    inputs += ('<details><summary>验收证据 / 操作原因</summary>'
                               '<textarea name="note" placeholder="验收说明、人工结果或暂停原因"></textarea></details>')
                form = f'<form method="post"><input type="hidden" name="task" value="{html.escape(task["id"], quote=True)}">{inputs}{buttons}</form>'
                if record.status.value == "blocked":
                    form = '<span class="muted">前置任务验收通过后自动解锁</span>'
                if record.status == TaskStatus.DONE:
                    task_id = html.escape(task["id"], quote=True)
                    options = "".join(
                        f'<option value="{key}">{label}</option>' for key, label in RETEST_VERDICTS.items()
                    )
                    history = ""
                    for retest in retests.get(task["id"], []):
                        history += f'<p>{RETEST_VERDICTS[retest["verdict"]]}</p>'
                        for field, label in (("note", "你的说明"), ("reply", "Agent 回复")):
                            if retest[field]:
                                history += f'<p>{label}</p><pre style="white-space:pre-wrap">{html.escape(retest[field])}</pre>'
                        if retest["note"] and task["id"] == project_review:
                            saved_note = html.escape(retest["note"], quote=True)
                            history += (
                                '<button type="button" class="reuse-feedback" '
                                f'data-feedback="{saved_note}">用这条作为修改意见</button>'
                            )
                    reopen = " data-reopen" if task["id"] == retest_task else ""
                    notice = f"<p>{html.escape(message)}</p>" if reopen else ""
                    is_project = task["id"] == project_review
                    button = "整体验收 / 与 Agent 聊聊" if is_project else "复验 / 与 Agent 聊聊"
                    revision_button = (
                        '<button name="action" value="generate-revision">生成新版计划草案</button>'
                        if is_project else ""
                    )
                    dialog = f'''<button type="button" onclick="this.nextElementSibling.showModal()">{button}</button><dialog class="retest-dialog"{reopen} aria-labelledby="retest-{task_id}">
                        <form method="dialog" class="dialog-close"><button aria-label="关闭">关闭</button></form>
                        <h2 id="retest-{task_id}">{task_id} · 人工复验与修改讨论</h2>
                        {notice}<div class="retest-history">{history}</div>
                        <form method="post" class="retest-form"><input type="hidden" name="task" value="{task_id}">
                        <label>复验结果 <select name="verdict">{options}</select></label>
                        <label>说明或想改的地方（选填）<textarea name="note" maxlength="2400"></textarea></label>
                        <button name="action" value="retest">保存复验</button>
                        <button name="action" value="discuss-retest">发送给 Agent</button>{revision_button}<p role="status" class="retest-status"></p></form></dialog>'''
                    if is_project:
                        project_dialog = dialog
                        form += '<span class="muted">查看页首的整体验收入口</span>'
                    else:
                        form += dialog
                rows.append("<tr>" + cells + "<td>" + form + "</td></tr>")
            body = """<!doctype html><html lang="zh-CN" translate="no"><meta charset="utf-8"><meta name="google" content="notranslate"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Part-2 执行看板</title>
            <style>body{font:16px sans-serif;background:#f4f6fa;color:#182536;padding:32px}
            table{width:100%;border-collapse:collapse;background:white}td,th{padding:12px;border-bottom:1px solid #ddd;text-align:left}
            input{padding:8px;max-width:150px}button{padding:8px;margin:4px;cursor:pointer}
            td{overflow-wrap:break-word;vertical-align:top}h1{font-size:28px}
body{font-family:"Segoe UI","Microsoft YaHei",sans-serif;margin:0;padding:24px}
table{table-layout:fixed;border-radius:12px}th{font-size:13px;color:#59677a}
td:first-child,th:first-child{width:70px;white-space:nowrap}
td:nth-child(2),th:nth-child(2){width:25%}
td:nth-child(4),th:nth-child(4){width:95px;white-space:nowrap}
td:nth-child(5),th:nth-child(5){width:65px}
td:nth-child(6){font-size:12px;overflow-wrap:anywhere}
td:last-child,th:last-child{width:230px}
button{background:#255bd7;color:white;border:0;border-radius:6px}
input,textarea{box-sizing:border-box;border:1px solid #cbd3df;border-radius:6px;width:100%;max-width:none}
details{font-size:12px;margin:8px 0;color:#59677a}textarea{padding:8px;min-height:70px}
.retest-dialog{box-sizing:border-box;width:min(640px,calc(100% - 32px));max-height:85vh;border:0;border-radius:16px;padding:24px;color:#182536}
.retest-dialog::backdrop{background:#18253680}.dialog-close{float:right}
.retest-history{max-height:38vh;overflow:auto;margin-bottom:12px}
.retest-dialog label{display:block;margin:12px 0}
.muted{font-size:13px;color:#7b8797}</style><h1>Part-2 · 任务执行看板</h1>
            <p>先执行可执行的任务，查看产物并验收。后续任务将在依赖通过后自动解锁。</p>"""
            body += "<p>" + html.escape(message) + "</p>"
            body += f'<p role="status">{html.escape(revision_status)}</p>' + project_dialog
            if str(plan.get("confirmed_by") or "").strip():
                body += '<h2>自动试跑</h2><p>自动检查网页，失败时最多返工两轮。未配置专用场景时只检查加载。人工签收另行处理。</p>'
                body += f'<p role="status">{html.escape(trial_message)}</p>'
                if trial_engine is not None:
                    body += "<ul>"
                    for key, record in trial_engine.records.items():
                        state = "产物已校验" if record.status == TaskStatus.ARTIFACT_VERIFIED else statuses[record.status.value]
                        detail = record.result if record.status == TaskStatus.FAILED else ""
                        body += f"<li>{html.escape(key)} · {state} · 第 {record.attempts} 次 {html.escape(detail or '')}</li>"
                    body += "</ul>"
                    body += f"<p>试跑产物目录 <code>{html.escape(str(trial_root))}</code></p>"
                    if (trial_root / "preview").is_dir():
                        body += f'<p>初始组装目录（验证结果见上方） <code>{html.escape(str(trial_root / "preview"))}</code></p>'
                disabled = " disabled" if execution_lock.locked() else ""
                label = "继续试跑" if trial_engine is not None else "开始一键试跑"
                body += f'<form method="post"><button name="action" value="trial"{disabled}>{label}</button></form>'
            drafts = sorted(path for path in db_path.parent.glob(f"{db_path.stem}-revision-*.json") if not path.name.endswith(".review.json"))
            if drafts:
                body += "<h2>新版计划草案</h2><ul>"
                for path in drafts:
                    url = "/?" + urlencode({"revision": path.name})
                    body += f'<li><a href="{html.escape(url, quote=True)}">预览 {html.escape(path.name)}</a></li>'
                body += "</ul>"
            if revision:
                try:
                    path, draft, digest = revision_preview(revision)
                    review_path = path.with_suffix(".review.json")
                    body += "<h3>变更预览</h3>"
                    impact = compare_plans(plan, draft)
                    body += "<p>修改意见：" + html.escape(str(draft.get("change_request", ""))) + "</p>"
                    body += "<p>按任务依赖需重新验证：" + html.escape("、".join(impact["revalidate"]) or "无") + "</p>"
                    new_requirements = sorted(set(draft["requirement_ids"]) - set(plan["requirement_ids"]))
                    body += "<p>新增需求：" + html.escape("、".join(new_requirements) or "无") + "</p>"
                    old = {task["id"]: task for task in plan["tasks"]}
                    for task in draft["tasks"]:
                        previous = old.pop(task["id"], None)
                        if task == previous:
                            continue
                        label = "新增" if previous is None else "修改"
                        body += f'<details><summary>{label} · {html.escape(task["id"])} · {html.escape(task["name"])}</summary>'
                        body += "<pre>" + html.escape(json.dumps(
                            {"原任务": previous, "新版任务": task}, ensure_ascii=False, indent=2
                        )) + "</pre></details>"
                    if old:
                        body += "<p>移除任务：" + html.escape("、".join(old)) + "</p>"
                    review = json.loads(review_path.read_text(encoding="utf8")) if review_path.exists() else {}
                    if review.get("confirmed") and review.get("sha256") == digest:
                        body += "<p>这个版本的计划已确认，可以用于开启新一轮执行。</p>"
                        body += f'''<form method="post">
                            <input type="hidden" name="revision" value="{html.escape(path.name, quote=True)}">
                            <input type="hidden" name="digest" value="{digest}">
                            <button name="action" value="trial-revision">一键试跑 / 从断点继续（免逐项签收）</button></form>'''

                    else:
                        body += f'''<form method="post">
                            <input type="hidden" name="revision" value="{html.escape(path.name, quote=True)}">
                            <input type="hidden" name="digest" value="{digest}">
                            <button name="action" value="confirm-revision">确认这版计划</button></form>'''
                except (ValueError, OSError) as exc:
                    body += f"<p>{html.escape(str(exc))}</p>"
            if show_summary:
                records = engine.records
                total = len(records)
                accepted = sum(r.status.value == "done" for r in records.values())
                pending = sum(r.status.value == "awaiting_acceptance" for r in records.values())
                outputs = []
                for task in plan["tasks"]:
                    record = records[task["id"]]
                    if record.status.value not in {"done", "awaiting_acceptance"}:
                        continue
                    for path in task["outputs"]:
                        outputs.append(
                            f"<li><code>{html.escape(path)}</code> "
                            f"· {html.escape(task['id'])} · {statuses[record.status.value]}</li>"
                        )
                body += f"""
                <section style="background:white;border-radius:12px;padding:20px;margin:16px 0">
                <h2>成果总览</h2>
                <p>输入规格 <strong>{html.escape(str(plan.get('spec_id', '未登记')))}</strong>
                · 计划 {html.escape(str(plan.get('plan_id', '未登记')))}</p>
                <p><strong>{len(plan['requirement_ids'])} 条需求</strong> →
                <strong>{total} 个任务</strong> →
                <strong>{accepted} 项通过任务验收</strong> · {pending} 项待验收</p>
                <progress value="{accepted}" max="{total}" aria-label="任务验收进度"></progress>
                <h3>任务交付物</h3>
                <ul>{''.join(outputs) or '<li>暂未提交</li>'}</ul>
                <p class="muted">任务验收进度以当前运行记录为准。应用整体行为需单独验收。</p>
                </section>
                """
            if execution_notes:
                body += "<p><strong>最近执行提示：</strong>" + html.escape(
                    "；".join(execution_notes)
                ) + "</p>"
            if show_summary:
                body += '<h2>任务依赖图</h2><p>拖动任务卡片，连线会跟随。横向滚动查看后续任务。</p>'
                todo_labels = {
                    "T-001": ("搭好待办网页", "放好输入框、待办列表和筛选按钮。"),
                    "T-002": ("美化页面", "设置页面样式，让已完成、正在编辑等状态一眼可辨。"),
                    "T-003": ("保存待办数据", "管理条目的标题和完成状态，让刷新后还能找回待办。"),
                    "T-004": ("接通页面交互", "让新增、删除、勾选、计数和筛选真正能用。"),
                    "T-005": ("实现双击编辑", "双击改标题，回车或点到别处保存，按 Esc 取消。"),
                    "T-006": ("启动本地网页", "提供本地服务，让浏览器能打开页面和加载样式、脚本。"),
                    "T-007": ("编写使用说明", "写清楚怎么启动、怎么玩、怎样逐项验收。"),
                    "T-008": ("检查页面与服务", "编写自动检查，验证页面和资源能加载，缺失路径能正确报错。"),
                    "T-009": ("人工体验验收", "在浏览器实际操作，记录结果和发现的问题。"),
                } if plan.get("plan_id") == "plan-todo-web-001" else {}
                graph_data = html.escape(json.dumps([
                    {"id": t["id"], "name": todo_labels.get(t["id"], (t["name"], ""))[0],
                     "description": todo_labels.get(t["id"], ("", ""))[1],
                     "outputs": t["outputs"], "deps": t["depends_on"],
                     "status": statuses[records[t["id"]].status.value],
                     "state": records[t["id"]].status.value}
                    for t in plan["tasks"]
                ], ensure_ascii=False), quote=True)
                body += f'<div id="dag" data-tasks="{graph_data}"></div>'
                body += """
                <style>
                #dag{overflow:auto;height:490px;background:#eef3fa;border:1px solid #cbd5e1;border-radius:12px}
                #dag-board{position:relative;background-image:radial-gradient(#b8c8dd 1px,transparent 1px);background-size:18px 18px}
                #dag canvas{position:absolute;inset:0;pointer-events:none}
                .dag-card{position:absolute;width:195px;min-height:88px;box-sizing:border-box;padding:10px;
                background:white;border:1px solid #a9bbd4;border-left:5px solid #64748b;border-radius:8px;
                box-shadow:0 3px 10px #1e3a5f22;cursor:grab;touch-action:none;user-select:none;font-size:13px}
                .dag-card[data-state=done]{border-left-color:#15803d}
                .dag-card[data-state=ready],.dag-card[data-state=running]{border-left-color:#2563eb}
                .dag-card[data-state=awaiting_acceptance]{border-left-color:#c07712}
                .dag-card[data-state=failed]{border-left-color:#b91c1c}
                .dag-card strong{display:block;margin-bottom:5px}
                </style>
                <script>
                (() => {
                  const root = document.querySelector('#dag');
                  const tasks = JSON.parse(root.dataset.tasks);
                  const byId = new Map(tasks.map(t => [t.id, t]));
                  const levels = new Map();
                  function level(t) {
                    if (!levels.has(t.id)) {
                      levels.set(t.id, t.deps.length ? 1 + Math.max(...t.deps.map(id => level(byId.get(id)))) : 0);
                    }
                    return levels.get(t.id);
                  }
                  const board = document.createElement('div');
                  board.id = 'dag-board';
                  const canvas = document.createElement('canvas');
                  board.append(canvas);
                  root.append(board);
                  const detail = document.createElement('dialog');
                  detail.style.cssText = 'border:1px solid #a9bbd4;border-radius:12px;padding:24px;max-width:460px';
                  root.after(detail);
                  function openDetails(task) {
                    detail.replaceChildren();
                    const heading = document.createElement('h3');
                    heading.textContent = task.id + ' · ' + task.name;
                    detail.append(heading);
                    const dependencies = task.deps.map(id => id + ' ' + byId.get(id).name);
                    for (const text of [
                      task.description,
                      '当前状态：' + task.status,
                      '前置任务：' + (dependencies.join('、') || '无，可作为起点'),
                      '计划交付：' + (task.outputs.join('、') || '无文件')
                    ]) {
                      if (!text) continue;
                      const line = document.createElement('p');
                      line.textContent = text;
                      detail.append(line);
                    }
                    const close = document.createElement('button');
                    close.textContent = '关闭';
                    close.onclick = () => detail.close();
                    detail.append(close);
                    detail.showModal();
                  }
                  const ctx = canvas.getContext('2d');
                  const cards = new Map(), counts = new Map();
                  function draw() {
                    ctx.clearRect(0, 0, canvas.width, canvas.height);
                    ctx.strokeStyle = ctx.fillStyle = '#526b91';
                    ctx.lineWidth = 2;
                    for (const task of tasks) {
                      const to = cards.get(task.id);
                      for (const dep of task.deps) {
                        const from = cards.get(dep);
                        const x = from.offsetLeft + from.offsetWidth;
                        const y = from.offsetTop + from.offsetHeight / 2;
                        const end = to.offsetLeft, ey = to.offsetTop + to.offsetHeight / 2;
                        const bend = Math.max(24, Math.abs(end - x) / 2);
                        ctx.beginPath();
                        ctx.moveTo(x, y);
                        ctx.bezierCurveTo(x + bend, y, end - bend, ey, end, ey);
                        ctx.stroke();
                        ctx.beginPath();
                        ctx.moveTo(end, ey);
                        ctx.lineTo(end - 8, ey - 5);
                        ctx.lineTo(end - 8, ey + 5);
                        ctx.fill();
                      }
                    }
                  }
                  for (const task of tasks) {
                    const column = level(task);
                    const row = counts.get(column) || 0;
                    counts.set(column, row + 1);
                    const card = document.createElement('div');
                    card.className = 'dag-card';
                    card.dataset.state = task.state;
                    card.style.left = (24 + column * 245) + 'px';
                    card.style.top = (24 + row * 118) + 'px';
                    const title = document.createElement('strong');
                    title.textContent = task.id + ' · ' + task.status;
                    card.append(title, document.createTextNode(task.name));
                    const details = document.createElement('button');
                    details.textContent = '查看详情';
                    details.style.cssText = 'display:block;margin:5px 0 0;padding:3px 7px;font-size:11px';
                    details.onclick = () => openDetails(task);
                    card.append(details);
                    cards.set(task.id, card);
                    board.append(card);
                    card.onpointerdown = event => {
                      if (event.button !== 0 || event.target.closest('button')) return;
                      const dx = event.clientX - card.offsetLeft;
                      const dy = event.clientY - card.offsetTop;
                      card.setPointerCapture(event.pointerId);
                      card.onpointermove = move => {
                        card.style.left = Math.max(0, Math.min(board.clientWidth - card.offsetWidth, move.clientX - dx)) + 'px';
                        card.style.top = Math.max(0, Math.min(board.clientHeight - card.offsetHeight, move.clientY - dy)) + 'px';
                        draw();
                      };
                      card.onlostpointercapture = () => { card.onpointermove = null; };
                    };
                  }
                  canvas.width = Math.max(root.clientWidth, 30 + (Math.max(0, ...levels.values()) + 1) * 245);
                  canvas.height = Math.max(490, 30 + Math.max(0, ...counts.values()) * 118);
                  board.style.width = canvas.width + 'px';
                  board.style.height = canvas.height + 'px';
                  draw();
                })();
                </script>
                """

            body += "<table><tr><th>任务</th><th>名称</th><th>依赖</th><th>状态</th><th>尝试次数</th><th>结果</th><th>操作</th></tr>"
            body += "".join(rows) + "</table>"
            body += """<script>
              const reopened = document.querySelector('dialog[data-reopen]');
              if (reopened) {
                reopened.showModal();
                const history = reopened.querySelector('.retest-history');
                history.scrollTop = history.scrollHeight;
              }
              for (const button of document.querySelectorAll('.reuse-feedback')) {
                button.addEventListener('click', () => {
                  const input = button.closest('dialog').querySelector('textarea[name=note]');
                  input.value = button.dataset.feedback;
                  input.focus();
                });
              }
              for (const form of document.querySelectorAll('.retest-form')) {
                form.addEventListener('submit', event => {
                  if (form.dataset.pending) {
                    event.preventDefault();
                    return;
                  }
                  form.dataset.pending = 'true';
                  form.querySelector('.retest-status').textContent =
                    event.submitter?.value === 'discuss-retest'
                    ? 'Agent 正在回复，请稍候。' : '正在提交，请稍候。';
                });
              }
            </script>"""
            if execution_lock.locked():
                body += """<script>setTimeout(function(){if(!document.querySelector('input:focus,textarea:focus,dialog[open]'))location.reload();},5000)</script>"""
            encoded = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self):
            query = parse_qs(urlsplit(self.path).query)
            self.page(query.get("message", [""])[0], query.get("retest", [""])[0], query.get("revision", [""])[0])

        def redirect(self, message, *, retest="", revision=""):
            self.send_response(303)
            self.send_header("Location", "/?" + urlencode({"message": message, "retest": retest, "revision": revision}))
            self.end_headers()

        def do_POST(self):
            if not operation_lock.acquire(blocking=False):
                self.redirect("正在保存其他操作，请稍后再试")
                return
            try:
                self.perform_action()
            finally:
                operation_lock.release()

        def perform_action(self):
            nonlocal revision_status, trial_engine, trial_message
            # Reject browser cross-origin form submissions to the local service.
            # Both 127.0.0.1 and localhost are accepted because either is normal
            # for a local demo; the port still has to match this server.
            allowed_hosts = {
                f"127.0.0.1:{port}",
                f"localhost:{port}",
                f"[::1]:{port}",
            }
            origin = self.headers.get("Origin")
            origin_ok = origin is None or any(
                origin == f"http://{host}" for host in allowed_hosts
            )
            if self.headers.get("Host") not in allowed_hosts or not origin_ok:
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length > 16384:
                self.send_error(413)
                return
            values = parse_qs(self.rfile.read(length).decode("utf-8"))
            def value(name):
                return values.get(name, [""])[0]
            task_id, action = value("task"), value("action")
            if action == "trial-revision":
                revision = value("revision")
                try:
                    path, draft, digest = revision_preview(revision)
                    approval = json.loads(path.with_suffix(".review.json").read_text(encoding="utf8"))
                    if not approval.get("confirmed") or value("digest") != digest or approval.get("sha256") != digest:
                        raise PlanError("请先预览并确认当前版本的计划")
                    if not execution_lock.acquire(blocking=False):
                        raise PlanError("已有任务正在运行")
                    try:
                        revision_status = "已启动一键试跑，完成后会显示产物目录。"
                        Thread(target=run_revision_trial, args=(path, draft), daemon=True).start()
                    except Exception:
                        execution_lock.release()
                        raise
                except (ValueError, OSError) as exc:
                    self.redirect(str(exc), revision=revision)
                else:
                    self.redirect("一键试跑已启动", revision=revision)
                return
            if action == "confirm-revision":
                revision = value("revision")
                try:
                    path, _, digest = revision_preview(revision)
                    if value("digest") != digest:
                        raise PlanError("计划草案已经变更，请重新预览后再确认")
                    path.with_suffix(".review.json").write_text(
                        json.dumps({"confirmed": True, "sha256": digest}), encoding="utf8"
                    )
                except (ValueError, OSError) as exc:
                    self.redirect(str(exc), revision=revision)
                else:
                    self.redirect("新版计划已确认", revision=revision)
                return
            if action == "generate-revision":
                feedback = value("note").strip()
                if task_id != project_review or not feedback or len(feedback) > 2400:
                    self.redirect("请选择一条历史意见，或填写已确认的修改意见", retest=project_review or "")
                    return
                if engine.records[task_id].status != TaskStatus.DONE:
                    self.redirect("请完成整体验收后再生成新版计划")
                    return
                if not execution_lock.acquire(blocking=False):
                    self.redirect("已有任务或新版计划正在生成")
                    return
                revision_status = "正在后台生成新版任务计划，完成后会显示保存位置。"
                try:
                    Thread(target=generate_revision, args=(task_id, feedback), daemon=True).start()
                except Exception:
                    execution_lock.release()
                    raise
                self.redirect(revision_status)
                return
            try:
                if action == "trial":
                    if not str(plan.get("confirmed_by") or "").strip():
                        raise PlanError("请先核对并批准计划")
                    if not execution_lock.acquire(blocking=False):
                        raise PlanError("已有任务在后台运行")
                    try:
                        if trial_engine is None:
                            trial_engine = Orchestrator(plan, trial_db, trial=True)
                        trial_message = "正在后台试跑，页面会自动更新。"
                        Thread(target=background_trial, daemon=True).start()
                    except Exception:
                        execution_lock.release()
                        raise
                    self.redirect("")
                    return
                if action in {"run", "agent-run"}:
                    task = next(item for item in plan["tasks"] if item["id"] == task_id)
                    if task["type"] == "human":
                        raise PlanError("人工任务应使用开始人工任务/提交人工结果")
                    runner = execute_agent if action == "agent-run" else execute
                    if not execution_lock.acquire(blocking=False):
                        self.redirect("已有任务正在执行，当前操作未提交")
                        return
                    try:
                        Thread(target=background_run, args=(runner, task), daemon=True).start()
                    except Exception:
                        execution_lock.release()
                        raise
                    self.redirect("任务已在后台启动，页面会自动更新")
                    return
                elif action in {"retest", "discuss-retest"}:
                    task = next(item for item in plan["tasks"] if item["id"] == task_id)
                    if engine.records[task_id].status != TaskStatus.DONE:
                        raise PlanError("只有已完成的任务可以补录复验")
                    verdict, note = value("verdict"), value("note").strip()
                    if verdict not in RETEST_VERDICTS or len(note) > 2400:
                        raise PlanError("请选择复验结果，说明最多 2400 字")
                    reply = ""
                    if action == "discuss-retest":
                        if not note:
                            raise PlanError("请写下想讨论的问题，或直接保存复验")
                        history = [
                            json.loads(event["detail"]) for event in engine.events(task_id)
                            if event["event"] == "manual_retest"
                        ][-3:]
                        context = json.dumps(
                            {
                                "当前验收任务": task,
                                "项目任务计划": plan if task_id == project_review else None,
                                "近期讨论": history,
                                "本次意见": note,
                            },
                            ensure_ascii=False,
                        )
                        answer = request_json(
                            '根据任务验收标准与用户讨论修改方案。仅返回 JSON 对象 {"reply":"回复"}。'
                            "识别受影响的任务和文件，给出建议和复验步骤。不声称已修改文件或运行测试。\n" + context
                        )
                        reply = answer.get("reply") if isinstance(answer, dict) else None
                        if not isinstance(reply, str) or not reply.strip():
                            raise PlanError("Agent 没有返回有效回复，请重试")
                    engine.record_retest(task_id, verdict, note, reply)
                elif action == "start":
                    task = next(item for item in plan["tasks"] if item["id"] == task_id)
                    if task["type"] != "human":
                        raise PlanError("非人工任务请使用执行 Agent")
                    engine.start(task_id)
                elif action == "submit":
                    task = next(item for item in plan["tasks"] if item["id"] == task_id)
                    if task["type"] != "human":
                        raise PlanError("只有人工任务可以提交人工结果")
                    engine.submit_result(task_id, value("note"))
                elif action == "accept":
                    engine.accept(task_id, value("reviewer"), value("note"))
                elif action == "reject":
                    engine.reject(task_id, value("reviewer"), value("note"))
                elif action == "pause":
                    engine.pause(task_id, value("note"))
                elif action == "resume":
                    engine.resume(task_id, value("reviewer"))
                elif action == "retry":
                    engine.retry(task_id)
                else:
                    raise PlanError("未知操作")
                self.redirect("操作已保存", retest=task_id if action in {"retest", "discuss-retest"} else "")
            except (ModelRequestError, PlanError, OSError, StopIteration, sqlite3.Error) as exc:
                self.redirect(str(exc), retest=task_id if action in {"retest", "discuss-retest"} else "")

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", default="task-plan-v0.1.yaml")
    parser.add_argument("--db", default="data/orchestration.sqlite3")
    parser.add_argument("--port", type=int, default=8510)
    parser.add_argument("--show-summary", action="store_true", help="显示可选的成果总览")
    args = parser.parse_args()
    serve(args.plan, args.db, args.port, show_summary=args.show_summary)

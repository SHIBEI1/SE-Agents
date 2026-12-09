"""Local execution dashboard."""
import argparse
import html
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlencode

from .engine import Orchestrator, TaskStatus
from .executor import execute
from .agent_executor import execute_agent
from .plan import load_plan, PlanError


def serve(plan_path, db_path, port=8510, *, show_summary=False):
    plan = load_plan(plan_path)
    db_path = Path(db_path).resolve()
    engine = Orchestrator(plan, db_path, recover_running=True)
    artifacts = db_path.parent / (db_path.name + ".artifacts")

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
    class Handler(BaseHTTPRequestHandler):
        def page(self, message=""):
            rows = []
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
                rows.append("<tr>" + cells + "<td>" + form + "</td></tr>")
            body = """<!doctype html><html lang="zh-CN" translate="no"><meta charset="utf-8"><meta name="google" content="notranslate"><meta name="viewport" content="width=device-width,initial-scale=1"><title>作业二执行看板</title>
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
.muted{font-size:13px;color:#7b8797}</style><h1>任务执行看板</h1>
            <p>先执行可执行的任务，查看产物并验收。后续任务将在依赖通过后自动解锁。</p>"""
            body += "<p>" + html.escape(message) + "</p>"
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
            if execution_lock.locked():
                body += """<script>setTimeout(function(){if(!document.querySelector('input:focus,textarea:focus,dialog[open]'))location.replace('/');},5000)</script>"""
            encoded = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self):
            message = parse_qs(urlsplit(self.path).query).get("message", [""])[0]
            self.page(message)

        def redirect(self, message):
            self.send_response(303)
            self.send_header("Location", "/?" + urlencode({"message": message}))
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
            try:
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
                self.redirect("操作已保存")
            except (PlanError, OSError, StopIteration, sqlite3.Error) as exc:
                self.redirect(str(exc))

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", default="task-plan-v0.1.yaml")
    parser.add_argument("--db", default="data/orchestration.sqlite3")
    parser.add_argument("--port", type=int, default=8510)
    parser.add_argument("--show-summary", action="store_true", help="显示可选的成果总览")
    args = parser.parse_args()
    serve(args.plan, args.db, args.port, show_summary=args.show_summary)











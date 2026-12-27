"""Read-only projections. Only explicit button clicks dispatch work to the app."""

import hashlib
import io
import json
import re
import time
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import streamlit as st

from assignment3.build_ui import render_build_monitor
from assignment3.flow_graph import render_workflow_canvas, render_workflow_data
from integration.planning import STATUS_NAMES
from integration.presentation import CALL_STATUS, STAGES, STATUS
from integration.reporting import export_json, export_markdown
from integration.schemas import ROLE_NAMES
from integration.secret_guard import redact_secrets
from integration.ui_theme import (
    render_metric_strip,
    render_repair_timeline,
    render_section_header,
)

from .collector import collect_trace
from .diff import diff_revisions
from .postmortem import render_postmortem_markdown


def _elapsed(run):
    return run["elapsed"] + (max(0, time.time() - run["started"]) if run["started"] else 0)


def _run_header(run, board):
    status = run["status"]
    stage = STAGES.get(run["stage"], run["stage"] or "准备中")
    if status == "running":
        title, tone = "任务正在推进", "accent"
        next_step = "切换页签可查看当前阶段、模型调用和构建事件。"
    elif status == "waiting_input":
        title, tone = "等待你的确认", "warning"
        next_step = "下一步：回到主会话处理待确认问题，确认后从检查点继续。"
    elif status == "partial":
        title, tone = "部分结果已保存", "warning"
        next_step = "下一步：在“执行交互”中检查预算或待处理项，再继续任务。"
    elif status in {"failed", "interrupted"}:
        title, tone = "任务暂未顺利完成", "danger"
        next_step = "下一步：在“执行交互”中查看通俗诊断和恢复操作。"
    elif board.project_result:
        title, tone = "项目交付结果已生成", "success"
        next_step = "下一步：前往“交付中心”下载源码、报告与验收记录。"
    elif status == "completed":
        title, tone = "当前结果可供审阅", "success"
        next_step = "下一步：审阅主工作区结果，或在“交付中心”导出当前产物。"
    else:
        title, tone = STATUS.get(status, status), "default"
        next_step = "已保留当前检查点，可在“执行交互”中继续任务。"
    render_section_header(
        "activity", title, next_step, badge=f"{STATUS.get(status, status)} · {stage}", tone=tone,
    )


def _error_guidance(message):
    text = str(message).lower()
    if any(word in text for word in ("429", "rate limit", "限流", "too many")):
        return "模型请求触发限流", "等待片刻后重试即可，已完成的阶段不会丢失。"
    if any(word in text for word in ("budget", "token", "预算", "上限")):
        return "本次执行已达到预算上限", "部分结果已经保存，可在执行交互中调整上限并继续。"
    if any(word in text for word in ("timeout", "timed out", "connection", "网络", "连接")):
        return "暂时无法连接模型服务", "请检查网络与服务配置，然后从当前检查点重试。"
    if any(word in text for word in ("validation", "schema", "json", "校验", "格式")):
        return "模型返回内容未通过格式校验", "可直接重试当前阶段；若反复出现，请查看技术详情定位字段。"
    return "任务执行未完成", "查看技术详情确认原因，再从已保存的检查点恢复。"


def _stage_focus(data, run):
    options = list(dict.fromkeys(
        [event["stage"] for event in data["activities"] if event.get("stage")]
        + [call["task"].partition(":")[0] for call in data["model_calls"] if call.get("task")]
        + ([run["stage"]] if run.get("stage") else [])
    ))
    if not options:
        return None
    return st.selectbox(
        "阶段联动查看",
        [None, *options],
        format_func=lambda value: "全部阶段" if value is None else STAGES.get(value, value),
        key=f"obs-focus-{run['id']}",
        help="选择后，专家调用与活动记录只展示该阶段，顶部累计指标保持不变。",
    )


def _repair_attempts(events):
    rows = []
    repairs = []
    for event in events:
        if event["kind"] == "file_repair" and event["state"] == "completed":
            if event["subject"] and event["subject"] not in repairs:
                repairs.append(event["subject"])
            continue
        if event["kind"] != "acceptance":
            continue
        labels = {"passed": "通过", "failed": "未通过", "not_run": "未运行"}
        tones = {"passed": "success", "failed": "danger", "not_run": "warning"}
        state = event["state"]
        subject = event["subject"] or f"第 {len(rows) + 1} 次验收"
        rows.append({
            "title": f"{subject} · {labels.get(state, state)}",
            "detail": event["detail"],
            "files": repairs,
            "time": datetime.fromtimestamp(event["created"]).strftime("%H:%M:%S"),
            "tone": tones.get(state, "accent"),
        })
        repairs = []
    if repairs:
        rows.append({
            "title": "源码已修订 · 等待复验",
            "detail": "本轮修复已记录，尚未产生新的验收结果。",
            "files": repairs,
            "time": "",
            "tone": "accent",
        })
    return rows


def _project_archive(build, result):
    folder = Path(build.directory).resolve()
    output = io.BytesIO()
    count = 0
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, expected in sorted(result.files.items()):
            path = folder / name
            try:
                if path.resolve(strict=True) != path or path.stat().st_size > 2_000_000:
                    continue
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() != expected:
                    continue
            except (OSError, ValueError, RuntimeError):
                continue
            archive.writestr(f"project/{name}", content)
            count += 1
    return (output.getvalue() if count else None), count


def _safe_filename(name):
    return re.sub(r'[\\/:*?"<>|]+', "－", name)


def _table(rows):
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.caption("暂无记录。")


def _calls(calls, prefix):
    filters = {}
    for key, title, labels in (
        ("phase", "阶段", STAGES),
        ("role", "角色", ROLE_NAMES),
        ("status", "状态", CALL_STATUS),
    ):
        choices = list(dict.fromkeys(c[key] for c in calls))
        filters[key] = st.multiselect(
            title,
            choices,
            format_func=lambda v, names=labels: names.get(v, v),
            key=f"{prefix}-{key}",
            placeholder="全部" + title,
        )
    _table(
        [
            {
                "阶段": STAGES.get(c["phase"], c["phase"]),
                "角色": ROLE_NAMES.get(c["role"], c["role"]),
                "状态": CALL_STATUS.get(c["status"], c["status"]),
                "对象": c["subject"],
                "模型": c["model"],
                "秒": c["elapsed"],
                "Token": c["tokens"],
                "缓存": c["cached_tokens"],
                "诊断": c["diagnostic"],
            }
            for c in reversed(calls)
            if all(not values or c[k] in values for k, values in filters.items())
        ]
    )


def _telemetry(store, run, board, config, live):
    run_id = run["id"]
    data = store.trace_bundle(run_id)
    calls = data["model_calls"]
    stages = defaultdict(lambda: {"请求": 0, "秒": 0, "Token": 0, "缓存": 0})
    inputs = 0
    for call in calls:
        call["phase"] = call["task"].partition(":")[0]
        if call["status"] == "cached":
            continue
        stats = stages[call["phase"]]
        stats["请求"] += 1
        stats["秒"] += call["elapsed"] or 0
        stats["Token"] += call["tokens"] or 0
        stats["缓存"] += call["cached_tokens"]
        inputs += (json.loads(call["usage"] or "{}") or {}).get("prompt_tokens") or 0
    seconds = _elapsed(run)
    count = sum(r["请求"] for r in stages.values())
    tokens = sum(r["Token"] for r in stages.values())
    cached = sum(r["缓存"] for r in stages.values())
    render_metric_strip([
        ("累计运行", f"{seconds:.1f}s", "default"),
        ("模型调用", str(count), "accent"),
        ("总 Token", f"{tokens:,}", "default"),
        ("输入缓存命中率", f"{cached / inputs:.1%}" if inputs else "—", "teal"),
    ])
    selected = _stage_focus(data, run)
    visible_calls = [call for call in calls if not selected or call["phase"] == selected]
    visible_events = [
        event for event in data["activities"] if not selected or event.get("stage") == selected
    ]
    if selected:
        st.caption(
            f"正在联动查看「{STAGES.get(selected, selected)}」："
            f"{len(visible_calls)} 次模型调用 · {len(visible_events)} 条活动记录"
        )
    st.caption("当前会话预算 · 模型用量按已返回计量统计，复用本地结果不重复计费")
    for label, used, limit in [
        ("请求", count, config.build_max_calls if board.project_build else config.max_calls),
        ("Token", tokens, config.build_max_tokens if board.project_build else config.max_tokens),
        ("秒", int(seconds), config.max_seconds),
    ]:
        if limit is not None:
            st.progress(min(1.0, used / limit), text=f"{label}  {used:,} / {limit:,}")
    if config.token_price_per_million:
        cost = tokens * config.token_price_per_million / 1_000_000
        st.caption(f"按已返回用量估算 {cost:.4f} 元，每百万 Token {config.token_price_per_million:g} 元。")
    if board.project_build:
        render_build_monitor(store, run, board, live=live, telemetry=False)
        st.markdown("**验收与自动修复**")
        repairs = _repair_attempts(data["activities"])
        if repairs:
            render_repair_timeline(repairs)
        else:
            st.caption("尚未产生验收记录。进入运行验收后，这里会展示每轮结果与修订文件。")
    with st.expander("阶段分布"):
        st.caption("秒数为各阶段模型请求的累计耗时，包含并行请求。")
        _table([{"阶段": STAGES.get(k, k), **r} for k, r in stages.items()])
    with st.expander(f"专家与模型调用（{len(visible_calls)} 次）", expanded=bool(selected)):
        roles = defaultdict(lambda: {"调用": 0, "失败": 0, "秒": 0, "Token": 0})
        for call in visible_calls:
            role = ROLE_NAMES.get(call["role"], call["role"])
            stats = roles[role]
            stats["调用"] += 1
            stats["失败"] += call["status"] in {"request_error", "rejected", "invalid_output"}
            stats["秒"] += call["elapsed"] or 0
            stats["Token"] += call["tokens"] or 0
        _table([{"角色": role, **stats} for role, stats in roles.items()])
        _calls(visible_calls, "obs-" + run_id)
    with st.expander(f"活动记录（{len(visible_events)} 条）", expanded=bool(selected)):
        search = st.text_input(
            "搜索活动", placeholder="搜索阶段、文件或事件内容", key=f"obs-log-search-{run_id}"
        ).strip().casefold()
        failed_only = st.checkbox("只看异常", key=f"obs-log-errors-{run_id}")
        latest_first = st.checkbox("最新优先", value=True, key=f"obs-log-order-{run_id}")
        abnormal = {"failed", "blocked", "warning", "stopped", "request_error", "rejected"}
        filtered = [
            event for event in visible_events
            if search in f"{event.get('subject', '')} {event['detail']}".casefold()
            and (not failed_only or event.get("state") in abnormal)
        ]
        if live:
            filtered = filtered[-50:]
        if latest_first:
            filtered = reversed(filtered)
        found = False
        for event in filtered:
            found = True
            stamp = datetime.fromtimestamp(event["created"]).strftime("%H:%M:%S")
            revision = event["revision"] if event["revision"] is not None else "—"
            subject = f" · {event['subject']}" if event.get("subject") else ""
            st.text(f"{stamp} · v{revision}{subject} · {event['detail']}")
        if not found:
            st.caption("当前筛选条件下没有活动记录。")


def _resume(service, run, pause, config, actions):
    key = f"obs-limit-{run['id']}-{run['revision']}"
    if pause.kind == "graph_steps":
        if st.button("从检查点继续", key=key):
            actions["budget"](run["id"], run["revision"])
        return
    if config.auto_expand_budget is True and pause.kind in {"calls", "tokens", "seconds"}:
        if st.button("自动调整预算并继续", key=key):
            actions["resume"](run["id"])
        return
    old, maximum = service.resume_bounds(pause, config)
    if maximum is not None and maximum <= old:
        st.warning("已达配置允许的上限。")
        return
    label = {"calls": "请求次数", "seconds": "运行秒数", "tokens": "Token", "rounds": "协商轮次"}[
        pause.kind
    ]
    scope = pause.phase or ("构建" if pause.build else "任务")
    value = old + (50000 if pause.kind == "tokens" else 1)
    limit = st.number_input(
        f"{scope} · {label}新上限（原 {old}）",
        min_value=old + 1,
        max_value=maximum,
        value=min(value, maximum or value),
        key=key,
    )
    if st.button("更新上限并恢复", key=key + "-apply"):
        actions["budget"](run["id"], run["revision"], int(limit))


def _task_queue(run, eng, actions, enabled):
    if not eng or not eng.plan or not eng.tasks:
        return
    st.markdown("**可启动与待验收任务**")
    queue = [
        t
        for t in eng.plan.tasks
        if t.id in eng.tasks and eng.tasks[t.id].status in {"ready", "review"}
    ]
    if not queue:
        st.caption("当前没有可启动或待验收的任务。")
        return
    for t in queue:
        progress = eng.tasks[t.id]
        st.text(f"{STATUS_NAMES[progress.status]} · {t.id} · {t.title}")
        if not enabled:
            continue
        key = f"obs-task-{run['id']}-{t.id}-{run['revision']}"
        if progress.status == "ready" and t.kind != "human" and progress.attempts < 3:
            if st.button(f"执行 {t.id}", key=key):
                actions["task"](run["id"], run["revision"], t.id)
        elif st.button(f"在执行看板核对 {t.id}", key=key):
            st.session_state[f"task-{run['id']}"] = t.id
            st.info("已选中该任务。请在主区执行看板核对完成标准和交付证据。")


def _control(service, run, board, config, actions, live):
    status = run["status"]
    st.markdown(f"**{STATUS.get(status, status)} · {STAGES.get(run['stage'], run['stage'])}**")
    if message := run["error"] or board.stop_reason:
        title, advice = _error_guidance(message)
        if status == "failed":
            st.error(f"{title}：{advice}")
        else:
            st.warning(f"{title}：{advice}")
        with st.expander("查看技术详情"):
            st.text(redact_secrets(message))
    if status == "running":
        if st.button("停止任务", key="obs-stop-" + run["id"], disabled=bool(run["cancel"])):
            actions["stop"](run["id"])
            st.rerun()
    elif status == "waiting_input":
        questions = [m for m in service.store.chat_messages(run["id"]) if m["kind"] == "question"]
        if questions:
            st.text(redact_secrets(questions[-1]["content"]))
        st.info("请在主会话核对当前门禁并回复，确认后流程将继续。")
    elif (
        not live
        and config.mode != "mock"
        and (pause := service.resumable_pause(run, board, config))
    ):
        _resume(service, run, pause, config, actions)
    if config.mode == "mock":
        st.caption("模拟会话仅供查看。")
    if not board.project_build:
        _task_queue(
            run,
            board.engineering,
            actions,
            not live and config.mode != "mock" and status == "completed",
        )


def _history(store, run_id, rows):
    versions = {r["revision"]: r["stage"] for r in rows if r["run_id"] == run_id}
    if not versions:
        return

    def label(rev):
        return f"v{rev} · {STAGES.get(versions[rev], versions[rev])}"

    keys = sorted(versions)
    left = st.selectbox(
        "起始版本", keys, index=max(0, len(keys) - 2), format_func=label, key="obs-left-" + run_id
    )
    right = st.selectbox(
        "查看版本", keys, index=len(keys) - 1, format_func=label, key="obs-right-" + run_id
    )
    board = store.board(run_id, right)
    eng = board.engineering
    spec = (eng.requirements or eng.design) if eng else None
    st.text(
        f"v{right} · {len(board.options)} 个候选 · {len(board.objections)} 条异议 · "
        f"{len(spec.requirements) if spec else 0} 条需求 · {len(eng.plan.tasks) if eng and eng.plan else 0} 个任务"
    )
    changes = diff_revisions(store, run_id, left, right).model_dump()
    found = False
    for field, title in (
        ("candidates", "候选方案"),
        ("objections", "异议"),
        ("requirements", "需求"),
        ("modules", "设计模块"),
        ("tasks", "任务与排期"),
    ):
        delta = changes[field]
        if any(delta.values()):
            found = True
            st.markdown(
                f"**{title}** · 新增 {len(delta['added'])} · 删除 {len(delta['removed'])} · 修改 {len(delta['changed'])}"
            )
            st.json(delta, expanded=1)
    if changes["closed_objections"]:
        st.text("关闭异议　" + "、".join(changes["closed_objections"]))
    if not found:
        st.caption("两个版本在上述五类记录中没有差异。")


def _lineage(matrix, board, key):
    rows = matrix.get("rows", [])
    tasks = {t["id"]: t for t in matrix.get("tasks", [])}
    refs = [r["requirement_id"] for r in rows]
    if not refs and not tasks:
        st.caption("生成需求或任务后可查询来源和验收证据。")
        return
    selected = st.selectbox("需求或任务 ID", list(dict.fromkeys(refs + list(tasks))), key=key)
    for row in rows:
        ids = list(dict.fromkeys(row["development_tasks"] + row["verification_ids"]))
        if selected != row["requirement_id"] and selected not in ids:
            continue
        st.text(f"{row['requirement_id']} · {row['description']} · {row['state_label']}")
        sources = row["source_ids"]
        decisions = [matrix["decisions"][d] for d in row.get("decision_ids", [])]
        claims = [ref for d in decisions for ref in d["source_claim_ids"]]
        issues = [ref for d in decisions for ref in d["objection_ids"]]
        progress = board.engineering.tasks if board.engineering else {}
        records = matrix.get("decision_log", {})
        links = [ref for d in decisions for ref in d["source_decision_ids"]]
        chain = {
            "用户原话与观点": {
                k: v
                for k, v in {**matrix.get("sources", {}), **matrix.get("claims", {})}.items()
                if k in sources + claims
            },
            "来源": sources,
            "来源依据": row.get("source_reason"),
            "人工决定": {k: records[k] for k in links if k in records},
            "异议": {k: matrix["issues"].get(k) for k in issues},
            "裁决": decisions,
            "设计模块": [
                item
                for item in matrix.get("design", {}).get("modules", [])
                if item["id"] in row["modules"]
            ],
            "验收用例": row["test_cases"],
            "任务": [tasks[k] for k in ids if k in tasks],
            "验收条件": row["acceptance"],
            "证据": row["evidence"],
            "文件 SHA-256": {
                k: progress[k].sha256 for k in ids if k in progress and progress[k].sha256
            },
            "缺口": row["verification_gaps"],
        }
        st.json(redact_secrets(json.dumps(chain, ensure_ascii=False)), expanded=1)


def _compare_runs(store, run_id):
    history = {row["id"]: row for row in store.list_runs()}
    alternatives = [task_id for task_id in history if task_id != run_id]
    if not alternatives:
        st.caption("再完成一个任务后，可在这里对比运行状态、耗时与模型用量。")
        return
    selected = st.selectbox(
        "选择对比任务",
        alternatives,
        format_func=lambda task_id: history[task_id]["name"],
        key=f"obs-compare-{run_id}",
    )
    current = store.run(run_id)
    other = store.run(selected)
    current_calls = store.call_log(run_id)
    other_calls = store.call_log(selected)
    st.dataframe(
        [
            {
                "指标": label,
                "当前任务": current_value,
                "对比任务": other_value,
            }
            for label, current_value, other_value in (
                ("任务", current["name"], other["name"]),
                ("状态", STATUS.get(current["status"], current["status"]),
                 STATUS.get(other["status"], other["status"])),
                ("累计运行", f"{_elapsed(current):.1f}s", f"{_elapsed(other):.1f}s"),
                ("模型调用", len(current_calls), len(other_calls)),
                ("总 Token", sum(call["tokens"] or 0 for call in current_calls),
                 sum(call["tokens"] or 0 for call in other_calls)),
            )
        ],
        hide_index=True,
        width="stretch",
    )


def _review(service, run_id):
    store = service.store
    trace = collect_trace(store, run_id)
    markdown = render_postmortem_markdown(trace)
    downloads = st.columns(2)
    downloads[0].download_button(
        "下载全流程 Trace",
        trace.model_dump_json(indent=2),
        f"workflow-trace-{run_id}.json",
        "application/json",
        key="obs-json-" + run_id,
        on_click="ignore",
        width="stretch",
    )
    downloads[1].download_button(
        "下载复盘报告",
        markdown,
        f"postmortem-{run_id}.md",
        "text/markdown",
        key="obs-md-" + run_id,
        on_click="ignore",
        width="stretch",
    )
    runs = trace.run_meta["runs"]
    if len(runs) > 1:
        st.caption("复盘合并来源会话及对应构建。版本号仅在各自会话内有效。")
    with st.expander("历史任务对比"):
        _compare_runs(store, run_id)
    with st.expander("查看完整复盘报告"):
        st.markdown(markdown)
    with st.expander("版本回放与差异"):
        target = st.selectbox(
            "回放会话",
            [r["id"] for r in runs],
            index=next(i for i, r in enumerate(runs) if r["id"] == run_id),
            key="obs-run-" + run_id,
        )
        _history(store, target, trace.revisions_summary)
    with st.expander("端到端血缘查询"):
        source = runs[0]
        _lineage(
            trace.trace_matrix,
            store.board(source["id"], source["revision"]),
            "obs-lineage-" + run_id,
        )


def _delivery(service, run, board, config):
    store = service.store
    run_id = run["id"]
    if board.project_build:
        build = board.project_build
        result = board.project_result
        try:
            source_run = store.run(build.source_run_id)
            source_board = store.board(build.source_run_id, build.source_revision)
            source_config = service.config(build.source_run_id)
        except ValueError:
            source_run = source_board = source_config = None
        report_available = bool(
            source_board
            and (
                source_board.technical_report or source_board.proposal
                or source_board.options or source_board.outcome
            )
        )
        archive, archived = _project_archive(build, result) if result else (None, 0)
        acceptance = result.acceptance if result else None
        render_metric_strip([
            ("项目源码", f"{len(result.files)} 个文件" if result else "尚未生成",
             "success" if result else "default"),
            ("技术报告", "可下载" if report_available else "尚未生成",
             "success" if report_available else "default"),
            ("验收记录", {"passed": "通过", "failed": "未通过", "not_run": "未运行"}.get(
                acceptance.status, "尚未运行") if acceptance else "尚未运行",
             {"passed": "success", "failed": "danger"}.get(
                 acceptance.status, "warning") if acceptance else "default"),
            ("复盘记录", "可下载", "accent"),
        ])
        st.caption("项目保存目录")
        st.code(build.directory, language=None)
        if not result:
            st.info("构建完成后，这里会集中提供源码、技术报告、验收记录和复盘文件。")
        elif archived < len(result.files):
            st.warning("部分文件已移动、修改或超过单文件打包限制，因此未包含在 ZIP 中。")
        report_data = (
            export_markdown(
                source_board, source_config, source_run, store.call_log(build.source_run_id),
            ) if report_available else ""
        )
        trace = collect_trace(store, run_id)
        postmortem = render_postmortem_markdown(trace)
        first, second = st.columns(2)
        first.download_button(
            "下载项目源码 ZIP", archive or b"", f"{_safe_filename(run['name'])}－项目源码.zip",
            "application/zip", key=f"delivery-zip-{run_id}", disabled=archive is None,
            icon=":material/folder_zip:", width="stretch", on_click="ignore",
        )
        source_title = source_run["name"] if source_run else build.source_name
        second.download_button(
            "下载技术报告", report_data, f"{_safe_filename(source_title)}－技术报告.md",
            "text/markdown", key=f"delivery-report-{run_id}", disabled=not report_available,
            icon=":material/download:", width="stretch", on_click="ignore",
        )
        first.download_button(
            "下载验收记录",
            redact_secrets(acceptance.model_dump_json(indent=2)) if acceptance else "",
            f"{_safe_filename(run['name'])}－验收记录.json", "application/json",
            key=f"delivery-acceptance-{run_id}", disabled=acceptance is None,
            icon=":material/download:", width="stretch", on_click="ignore",
        )
        second.download_button(
            "下载构建复盘", postmortem, f"postmortem-{run_id}.md", "text/markdown",
            key=f"delivery-postmortem-{run_id}", icon=":material/download:",
            width="stretch", on_click="ignore",
        )
        st.caption("源码 ZIP 仅打包仍与原构建哈希一致的文件；单文件预览可在主工作区查看。")
        return

    available = bool(
        board.technical_report or board.proposal or board.options or board.outcome
    )
    if not available:
        st.info("暂无可交付文件。完成方案论证或技术编排后，可在这里统一下载报告与分析数据。")
        return
    engineering = board.engineering
    spec = (engineering.requirements or engineering.design) if engineering else None
    report_title = (
        "任务编排" if engineering and engineering.plan
        else "技术报告" if board.technical_report
        else "设计规格" if engineering and engineering.design else "论证摘要"
    )
    render_metric_strip([
        ("当前产物", report_title, "accent"),
        ("需求条目", str(len(spec.requirements)) if spec else "—", "default"),
        ("开发任务", str(len(engineering.plan.tasks)) if engineering and engineering.plan else "—",
         "default"),
        ("任务状态", STATUS.get(run["status"], run["status"]),
         "success" if run["status"] == "completed" else "warning"),
    ])
    calls = store.call_log(run_id)
    filename = _safe_filename(run["name"])
    first, second = st.columns(2)
    first.download_button(
        f"下载{report_title}", export_markdown(board, config, run, calls),
        f"{filename}－{report_title}.md", "text/markdown", key=f"delivery-report-{run_id}",
        type="primary", icon=":material/download:", width="stretch", on_click="ignore",
    )
    second.download_button(
        "导出分析数据", export_json(board, config, run, calls), f"{filename}－分析数据.json",
        "application/json", key=f"delivery-data-{run_id}", icon=":material/data_object:",
        width="stretch", on_click="ignore",
    )
    st.caption("需要查看版本差异或需求来源时，可切换到“追溯复盘”。")


def render_panel(service, run, board, actions, *, live=False):
    run_id = run["id"]
    current = service.store.run(run_id) if live else run
    snapshot = service.store.board(run_id, current["revision"]) if live else board
    _run_header(current, snapshot)
    tabs = st.tabs(
        ["流程图", "运行观测", "执行交互", "追溯复盘", "交付中心"],
        key="obs-tabs-" + run_id,
        on_change="rerun",
    )
    index = next((i for i, tab in enumerate(tabs) if tab.open), 0)

    def contents():
        latest = service.store.run(run_id) if live else run
        latest_board = service.store.board(run_id, latest["revision"]) if live else board
        config = service.config(run_id)
        if index == 0:
            render_workflow_data(service.store, latest, latest_board, config)
        elif index == 1:
            _telemetry(service.store, latest, latest_board, config, live)
        elif index == 2:
            _control(service, latest, latest_board, config, actions, live)
        elif index == 3:
            _review(service, run_id)
        else:
            _delivery(service, latest, latest_board, config)

    with tabs[index]:
        if index == 0:
            render_workflow_canvas()
        if live:
            st.fragment(run_every="1s")(contents)()
        else:
            contents()

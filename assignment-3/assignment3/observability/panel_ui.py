"""Read-only projections. Only explicit button clicks dispatch work to the app."""

import json
import time
from collections import defaultdict

import streamlit as st

from assignment3.build_ui import render_build_monitor
from assignment3.flow_graph import render_workflow_canvas, render_workflow_data
from integration.planning import STATUS_NAMES
from integration.presentation import CALL_STATUS, STAGES, STATUS
from integration.schemas import ROLE_NAMES
from integration.secret_guard import redact_secrets
from integration.ui_theme import render_metric_strip

from .collector import collect_trace
from .diff import diff_revisions
from .postmortem import render_postmortem_markdown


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
    seconds = run["elapsed"] + (max(0, time.time() - run["started"]) if run["started"] else 0)
    count = sum(r["请求"] for r in stages.values())
    tokens = sum(r["Token"] for r in stages.values())
    cached = sum(r["缓存"] for r in stages.values())
    render_metric_strip(
        [
            ("累计运行", f"{seconds:.1f}s", "default"),
            ("模型调用", str(count), "accent"),
            ("总 Token", f"{tokens:,}", "default"),
            ("输入缓存命中率", f"{cached / inputs:.1%}" if inputs else "—", "teal"),
        ]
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
    st.markdown("**阶段分布**")
    st.caption("秒数为各阶段模型请求的累计耗时，包含并行请求。")
    _table([{"阶段": STAGES.get(k, k), **r} for k, r in stages.items()])
    st.markdown("**模型调用**")
    _calls(calls, "obs-" + run_id)
    with st.expander("最近活动"):
        for e in reversed(data["activities"][-20:]):
            st.text(f"v{e['revision'] if e['revision'] is not None else '—'} · {e['detail']}")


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


def _review(store, run_id):
    trace = collect_trace(store, run_id)
    markdown = render_postmortem_markdown(trace)
    st.download_button(
        "下载全流程 Trace",
        trace.model_dump_json(indent=2),
        f"workflow-trace-{run_id}.json",
        "application/json",
        key="obs-json-" + run_id,
        on_click="ignore",
    )
    st.download_button(
        "下载复盘报告",
        markdown,
        f"postmortem-{run_id}.md",
        "text/markdown",
        key="obs-md-" + run_id,
        on_click="ignore",
    )
    runs = trace.run_meta["runs"]
    if len(runs) > 1:
        st.caption("复盘合并来源会话及对应构建。版本号仅在各自会话内有效。")
    st.markdown(markdown)
    with st.expander("版本回放与差异", expanded=True):
        target = st.selectbox(
            "回放会话",
            [r["id"] for r in runs],
            index=next(i for i, r in enumerate(runs) if r["id"] == run_id),
            key="obs-run-" + run_id,
        )
        _history(store, target, trace.revisions_summary)
    with st.expander("端到端血缘查询", expanded=True):
        source = runs[0]
        _lineage(
            trace.trace_matrix,
            store.board(source["id"], source["revision"]),
            "obs-lineage-" + run_id,
        )


def render_panel(service, run, board, actions, *, live=False):
    run_id = run["id"]
    tabs = st.tabs(
        ["流程图", "运行观测", "执行交互", "追溯复盘"], key="obs-tabs-" + run_id, on_change="rerun"
    )
    index = next((i for i, tab in enumerate(tabs) if tab.open), 0)

    def contents():
        current = service.store.run(run_id) if live else run
        snapshot = service.store.board(run_id, current["revision"]) if live else board
        config = service.config(run_id)
        if index == 0:
            render_workflow_data(service.store, current, snapshot, config)
        elif index == 1:
            _telemetry(service.store, current, snapshot, config, live)
        elif index == 2:
            _control(service, current, snapshot, config, actions, live)
        else:
            _review(service.store, run_id)

    with tabs[index]:
        if index == 0:
            render_workflow_canvas()
        if live:
            st.fragment(run_every="1s")(contents)()
        else:
            contents()

from __future__ import annotations

import json
import time
from datetime import datetime

import streamlit as st

from integration.presentation import CALL_STATUS, STAGES, STATUS
from integration.schemas import ROLE_NAMES
from integration.secret_guard import redact_secrets
from integration.ui_theme import render_metric_strip, render_phase_list, render_section_header

PHASES = (
    ("确认实现方向", ("project_probe", "project_clarify")),
    ("规划文件", ("project_plan",)),
    ("生成与修订源码", ("project_file", "project_runtime_repair")),
    ("审查项目", ("project_review", "project_review_clarify")),
    ("运行验收", ("project_verify",)),
    ("写入项目", ("project_build",)),
)
STATES = {
    **STATUS,
    "started": "进入阶段",
    "running": "进行中",
    "completed": "已完成",
    "passed": "通过",
    "not_run": "未运行",
    "needs_review": "有待处理项",
    "cancel_requested": "正在停止",
}


def summarize_build(run, events, result):
    files = {}
    latest_plan = max((i for i, event in enumerate(events) if event["kind"] == "plan"), default=0)
    current_paths = set(result.files) if result else None
    for event in events[latest_plan:]:
        kind, path = event["kind"], event["subject"]
        if current_paths is not None and path not in current_paths:
            continue
        if kind == "file_plan":
            files.setdefault(path, {"文件": path, "用途": event["detail"], "状态": "待生成"})
        elif kind in {"file", "file_repair"}:
            file = files.setdefault(path, {"文件": path, "用途": "", "状态": "待生成"})
            file["状态"] = STATES[event["state"]]
            file["最近操作"] = "修订" if kind == "file_repair" else "生成"
            file["耗时（秒）"] = event["elapsed"]
            if event["state"] == "running" and run["status"] not in {"queued", "running"}:
                file["状态"] = "已中断"

    phase_activity = {event["stage"] for event in events}
    phases = []
    for label, stages in PHASES:
        state = "已执行" if phase_activity.intersection(stages) else "—"
        if run["stage"] in stages:
            state = STATES.get(run["status"], run["status"])
        phases.append({"阶段": label, "状态": state})

    if result:
        phases[-1]["状态"] = "已写入"
        if not files:
            files = {
                path: {"文件": path, "用途": "", "状态": "已写入"}
                for path in sorted(result.files)
            }
    checks = [event["state"] for event in events if event["kind"] == "acceptance"]
    if result and result.acceptance:
        phases[-2]["状态"] = STATES[result.acceptance.status]
    elif checks and not (run["stage"] == "project_verify" and run["status"] == "running"):
        phases[-2]["状态"] = STATES[checks[-1]]
    return phases, list(files.values())


def render_delivery(run, board, build):
    if build.plan_fingerprint:
        from integration.delivery import delivery_evidence

        info = delivery_evidence(board)
        mode = json.loads(run["config"])["mode"]
        st.caption(f"{mode} · 来源 {build.source_run_id} · 设计 {build.design_fingerprint[:12]} "
                   f"· 计划 {build.plan_fingerprint[:12]}")
        st.write({"编排完成": info["orchestrated"],
                  "已生成任务产物数": sum(t["task_output"] for t in info["tasks"].values()),
                  "项目已写入": info["files_written"], "运行验证": info["runtime"],
                  "交付检查通过": info["delivery_checks_passed"]})
        for issue in info["deviations"]:
            st.warning(issue)
        with st.expander("任务、需求与交付证据"):
            st.json(info)


def render_build_monitor(store, run, board, *, live: bool = False, telemetry: bool = True):
    build = board.project_build
    run_id = run["id"]
    result = board.project_result
    events = store.activities(run_id)
    phases, files = summarize_build(run, events, result)
    elapsed = run["elapsed"]
    if run["started"] is not None:
        elapsed += max(0, time.time() - run["started"])
    status = STATES[run["status"]]
    if run["cancel"] and run["status"] == "running":
        status = STATES["cancel_requested"]

    stage = STAGES.get(run["stage"], "准备构建") if run["stage"] != "frame" else "准备构建"
    status_tone = {
        "completed": "success",
        "running": "accent",
        "waiting_input": "warning",
        "failed": "danger",
        "partial": "teal",
    }.get(run["status"], "default")
    if run["cancel"] and run["status"] == "running":
        status_tone = "warning"
    render_section_header(
        "activity",
        "构建执行状态",
        f"来源报告「{build.source_name}」· 第 {build.source_revision} 版",
        badge=status,
        tone=status_tone,
    )
    render_delivery(run, board, build)
    completed = sum(file["状态"] in {"已完成", "已写入"} for file in files)
    file_metric = f"{completed}/{len(files)}" if files else "—"
    render_metric_strip([
        ("当前阶段", stage, status_tone),
        ("累计运行", f"{elapsed:.1f}s", "default"),
        ("文件进度", file_metric, "teal"),
    ])
    if files:
        st.progress(completed / len(files), text=f"文件处理进度 {completed} / {len(files)}")
    render_phase_list(phases)
    if files:
        with st.expander("文件进度", icon=":material/folder_open:"):
            st.dataframe(files, hide_index=True, width="stretch")

    with st.expander("构建时间线", icon=":material/timeline:"):
        if not events:
            st.caption("当前还没有构建事件。")
        visible = events[-20:] if live else events
        if events and not live:
            stage_options = dict.fromkeys(event["stage"] for event in events if event["stage"])
            stage = st.selectbox(
                "筛选阶段", [None, *stage_options],
                format_func=lambda value: "全部阶段" if value is None else STAGES.get(value, value),
                key=f"trace-stage-{run_id}",
            )
            if stage:
                visible = [event for event in events if event["stage"] == stage]
        for event in reversed(visible):
            stamp = datetime.fromtimestamp(event["created"]).strftime("%H:%M:%S")
            subject = f" · {event['subject']}" if event["subject"] else ""
            duration = f" · {event['elapsed']:.1f} 秒" if event["elapsed"] is not None else ""
            st.text(f"{stamp}{subject} · {event['detail']}{duration}")
        if live and len(events) > 20:
            st.caption("运行结束或暂停后可查看全部记录。")

    calls = store.call_log(run_id)
    if live:
        if telemetry and calls:
            st.caption(f"模型请求 {len(calls)} 次")
            last = calls[-1]
            role = ROLE_NAMES.get(last["role"], last["role"])
            outcome = CALL_STATUS.get(last["status"], last["status"])
            st.text(f"最近一次请求 · {role} · {outcome}")
        return

    if telemetry:
        _call_table(calls)

    review = {
        "version": 1,
        "run_id": run_id,
        "status": run["status"],
        "stage": run["stage"],
        "elapsed_seconds": round(elapsed, 3),
        "source_run_id": build.source_run_id,
        "source_revision": build.source_revision,
        "report_hash": build.report_hash,
        "local_acceptance_enabled": build.verify_locally,
        "events": events,
        "model_calls": [
            {
                "stage": row["task"].partition(":")[0], "role": row["role"], "model": row.get("model"),
                "status": row["status"], "elapsed_seconds": row["elapsed"],
                "tokens": row["tokens"], "diagnostic": row["diagnostic"],
                "span_id": row["span_id"], "subject": row["subject"],
                "started_at": row["started_at"], "finished_at": row["finished_at"],
                "cached_tokens": row["cached_tokens"],
            }
            for row in calls
        ],
        "clarifications": [
            entry for entry in store.chat_messages(run_id)
            if any(
                stage in entry["request_id"].split(":")
                for stage in ("project_clarify", "project_review_clarify")
            )
        ],
        "delivery": result.model_dump() if result else None,
    }
    st.download_button(
        "下载构建复盘记录", redact_secrets(json.dumps(review, ensure_ascii=False, indent=2)),
        file_name=f"build-trace-{run_id}.json", mime="application/json",
        key=f"build-trace-{run_id}", icon=":material/download:", width="stretch",
    )



def _call_table(calls):
    call_rows = [
        {
            "阶段": STAGES.get(row["task"].partition(":")[0], "模型请求"),
            "角色": ROLE_NAMES.get(row["role"], row["role"]),
            "结果": CALL_STATUS.get(row["status"], row["status"]),
            "耗时（秒）": row["elapsed"],
            "Token": row["tokens"],
            "诊断": row["diagnostic"],
        }
        for row in calls
    ]
    with st.expander(f"模型请求记录（{len(calls)} 次）", icon=":material/api:"):
        if call_rows:
            st.dataframe(call_rows, hide_index=True, width="stretch")
        else:
            st.caption("暂无模型请求。")

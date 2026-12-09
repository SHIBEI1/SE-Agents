from __future__ import annotations

import json
from html import escape
from pathlib import Path

import streamlit as st

from integration.presentation import CALL_STATUS, STAGES
from integration.schemas import ROLE_NAMES

REPORT_STEPS = (
    "design_probe", "design_clarify", "report_scope", "report_architecture",
    "report_delivery", "report_tests", "report_review", "technical_report",
)
STAGE_BY_LABEL = {label: key for key, label in STAGES.items()}
EXECUTION_STATES = {
    "queued": "pending", "running": "running", "waiting_input": "waiting",
    "completed": "completed", "partial": "warning", "failed": "failed",
    "cancelled": "stopped", "interrupted": "stopped",
}
EVENT_STATES = {
    "completed": "completed", "passed": "completed", "failed": "failed",
    "needs_review": "warning", "not_run": "skipped", "running": "running",
}


def node(title, state, *, detail="", timestamp=None, duration=None):
    return {
        "title": title, "state": state, "detail": detail,
        "time": timestamp, "duration": duration,
    }


def stages(store, run, *, build=False):
    current = run["stage"]
    state = EXECUTION_STATES[run["status"]]
    if run["cancel"]:
        state = "stopped"
    events = store.activities(run["id"])
    calls_by_stage = {}
    if not build:
        for call in store.call_log(run["id"]):
            calls_by_stage.setdefault(call["task"].partition(":")[0], []).append(call)
    result = []
    active_stage = None
    for index, event in enumerate(events):
        kind = event["kind"]
        phase = event["stage"]
        if kind == "stage" or (kind is None and phase is None):
            phase = phase or STAGE_BY_LABEL.get(event["detail"])
            if phase and phase != active_stage:
                # Skip the preliminary report marker when chapter generation immediately follows.
                next_event = events[index + 1] if index + 1 < len(events) else {}
                next_stage = next_event.get("stage") or STAGE_BY_LABEL.get(next_event.get("detail"))
                if phase == "technical_report" and (next_stage or "").startswith("report_"):
                    active_stage = phase
                    continue
                if not build or phase.startswith("project_"):
                    calls = calls_by_stage.get(phase, [])
                    detail = "\n".join(
                        f"{ROLE_NAMES.get(call['role'], call['role'])} · "
                        f"{CALL_STATUS.get(call['status'], call['status'])}"
                        + (f" · {call['diagnostic']}" if call["diagnostic"] else "")
                        for call in calls
                    )
                    duration = sum(call["elapsed"] or 0 for call in calls) if calls else None
                    result.append((phase, node(
                        STAGES.get(phase, phase), "visited", detail=detail,
                        timestamp=event["created"], duration=duration,
                    )))
                active_stage = phase
        elif build and kind in {"file", "file_repair", "check", "review", "acceptance", "delivery"}:
            title = event["subject"] or event["detail"]
            if kind == "file_repair":
                title = f"修订 {title}"
            step_state = EVENT_STATES.get(event["state"], "visited")
            step = node(title, step_state, detail=event["detail"],
                        timestamp=event["created"], duration=event["elapsed"])
            if result and result[-1][1]["title"] == title and result[-1][1]["state"] == "running":
                result[-1] = (phase, step)
            else:
                result.append((phase, step))

    for phase, step in reversed(result):
        if phase == current:
            if step["state"] not in {"visited", "running"}:
                break
            if state in {"failed", "stopped"}:
                step.update(state=state, detail=run["error"] or step["detail"])
            elif state in {"waiting", "running"}:
                step["state"] = state
            break
    else:
        if state in {"running", "waiting", "failed", "stopped"} and current in STAGES:
            if not build or current.startswith("project_"):
                result.append((current, node(STAGES[current], state, detail=run["error"] or "")))
    return result


def workflow_graph(store, run, board, config):
    build = board.project_build
    report_run = run
    if build:
        try:
            report_run = store.run(build.source_run_id)
            if report_run["revision"] != build.source_revision:
                report_run = None
        except ValueError:
            report_run = None

    report = [node(
        "提交软件想法" if config.workflow_mode != "planning" else "导入设计规格",
        "completed", detail=board.idea, timestamp=report_run["created"] if report_run else None,
    )]
    report_stages = stages(store, report_run) if report_run else []
    if report_run:
        replies = store.chat_messages(report_run["id"])
        for phase, step in report_stages:
            if phase == "design_clarify":
                dialogue = [
                    entry["content"] for entry in replies
                    if "design_clarify" in entry["request_id"].split(":")
                ]
                step["detail"] = "\n\n".join(dialogue) or step["detail"]
    if board.technical_report:
        for phase, step in report_stages:
            if phase in REPORT_STEPS and step["state"] == "visited":
                step["state"] = "completed"
    if board.technical_report:
        status = "warning" if (
            build.source_report_partial if build else (board.outcome == "partial")
        ) else "completed"
        published = node("项目方案已生成", status, detail="\n".join(board.technical_report.sections))
        for phase, step in report_stages:
            report.append(step)
            if phase == "technical_report" and published:
                report.append(published)
                published = None
        if published:
            report.append(published)
    elif board.proposal and not any(phase == "technical_report" for phase, _ in report_stages):
        report.extend(step for _, step in report_stages)
        report.append(node("推荐方案已生成", "completed", detail="\n".join(board.proposal.sections)))
    else:
        report.extend(step for _, step in report_stages)
        if config.technical_mode and config.workflow_mode == "legacy":
            visited = {phase for phase, _ in report_stages}
            last = max((i for i, phase in enumerate(REPORT_STEPS) if phase in visited), default=-1)
            report.extend(node(STAGES[phase], "pending") for phase in REPORT_STEPS[last + 1:])

    if build or (board.technical_report and config.workflow_mode == "legacy"):
        build_run = run if build else store.latest_project_build(run["id"], run["revision"])
    else:
        build_run = None
    groups = [{"title": "方案设计", "nodes": report}]
    if build_run:
        build_board = board if build else store.board(build_run["id"], build_run["revision"])
        construction = [node("确认方案并开始构建", "completed", timestamp=build_run["created"])]
        construction.extend(step for _, step in stages(store, build_run, build=True))
        result = build_board.project_result
        if result:
            acceptance = result.acceptance
            construction.append(node(
                "交付项目", "completed" if acceptance and acceptance.status == "passed"
                and not result.review_notes else "warning",
                detail=f"已写入 {len(result.files)} 个文件。"
                + (acceptance.summary if acceptance else "")
                + ("\n" + "\n".join(result.review_notes) if result.review_notes else ""),
            ))
        elif build_run["status"] == "queued":
            construction.append(node("等待构建", "pending"))
        groups.append({"title": "项目构建", "nodes": construction})
    elif board.technical_report and config.workflow_mode == "legacy":
        groups.append({"title": "项目构建", "nodes": [node("确认方案并开始构建", "pending")]})
    return {"id": build.source_run_id if build else run["id"], "groups": groups}


def render_workflow_graph(store, run, board, config):
    graph = workflow_graph(store, run, board, config)
    template = Path(__file__).with_name("flow_canvas.html").read_text(encoding="utf-8")
    data = escape(json.dumps(graph, ensure_ascii=False), quote=True)
    st.html(template.replace("__FLOW_DATA__", data), unsafe_allow_javascript=True)

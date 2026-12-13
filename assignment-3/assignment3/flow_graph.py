from __future__ import annotations

import json
from collections import Counter, defaultdict
from functools import lru_cache
from html import escape
from pathlib import Path

import streamlit as st

from integration.presentation import CALL_STATUS, STAGES
from integration.schemas import ROLE_NAMES, RunConfig

REPORT_STEPS = (
    "design_probe", "design_clarify", "report_scope", "report_architecture",
    "report_delivery", "report_tests", "report_review", "technical_report",
)
PLANNING_STEPS = {"task_decompose", "plan_review", "plan_repair", "plan_confirm", "orchestrate"}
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


def phase_node(phase, state="visited", **kwargs):
    return {**node(STAGES.get(phase, phase), state, **kwargs), "phase": phase}


def call_summary(call):
    return {
        "role": ROLE_NAMES.get(call["role"], call["role"]),
        "state": CALL_STATUS.get(call["status"], call["status"]),
        "duration": call["elapsed"],
        "detail": call["diagnostic"],
    }


@lru_cache(maxsize=1)
def workflow_routes():
    from integration.workflow import Workshop

    graph = Workshop(None, None).build(None).get_graph()
    return tuple(
        (edge.source, edge.target)
        for edge in graph.edges if not edge.source.startswith("__") and not edge.target.startswith("__")
    )


def expand_divergence(store, run, report):
    if not run or not any(step.get("phase") == "diverge" for step in report):
        return report
    calls = defaultdict(list)
    for call in store.call_log(run["id"]):
        if call["task"].partition(":")[0] == "diverge":
            calls[call["role"]].append(call)
    expanded = []
    rounds = sum(step.get("phase") == "diverge" for step in report)
    for index, step in enumerate(report):
        if step.get("phase") != "diverge":
            expanded.append(step)
            continue
        joined = index + 1 < len(report) and report[index + 1].get("phase") == "cluster"
        branches = []
        for role, name in ROLE_NAMES.items():
            attempts = calls[role] if rounds == 1 else []
            if not attempts and not joined:
                continue
            status = attempts[-1]["status"] if attempts else None
            state = {
                "ok": "completed",
                "pending": "running" if run["status"] == "running" else "stopped",
                "unknown": "stopped",
            }.get(status, "failed")
            if joined:
                state = "completed"
            branch = {
                **node(f"{name} · 独立构思", state, timestamp=step["time"],
                       duration=sum(a["elapsed"] or 0 for a in attempts) if attempts else None),
                "phase": f"diverge_{role}", "parallel": "diverge",
                "calls": [call_summary(call) for call in attempts],
            }
            if state == "running":
                branch["running_since"] = step.get("running_since")
            branches.append(branch)
        expanded.extend(branches or [step])
    return expanded


REWORK_ROUTES = {
    ("problem_gate", "problem_explore"), ("requirements_confirm", "requirements_spec"),
    ("design_confirm", "engineering_design"), ("plan_review", "task_decompose"),
    ("plan_confirm", "task_decompose"), ("convergence_check", "respond"),
    ("plan_review", "plan_repair"), ("plan_confirm", "plan_repair"),
    ("divergence_gate", "supplement_divergence"), ("signoff", "revise"),
    ("proposal_confirm", "reopen_discussion"), ("proposal_confirm", "review_revision"),
}


def graph_edges(groups, *, build_plan=None):
    topology = set(workflow_routes())
    edges = []
    previous = []
    for section, group in enumerate(groups):
        occurrences = Counter()
        for step in group["nodes"]:
            key = step.get("file") or step.get("phase") or step["title"]
            occurrences[key] += 1
            step["id"] = f"{section}:{key}:{occurrences[key]}"
        steps = group["nodes"]
        last = []
        for step in steps:
            if stop_from := step.get("stop_from"):
                parent = next((item for item in last if item.get("phase") == stop_from), None)
                if parent:
                    step["branch_of"] = parent["id"]
                    edges.append({"source": parent["id"], "target": step["id"], "kind": "taken",
                                  "label": "用户选择停止"})
                    continue
            if step.get("parallel") and last and all(
                parent.get("parallel") == step["parallel"] for parent in last
            ):
                parents = previous
                last.append(step)
            else:
                parents = last or previous
                previous = parents
                last = [step]
            for parent in parents:
                pair = (parent.get("phase"), step.get("phase"))
                if (parent.get("parallel") or step.get("parallel")) and pair not in topology:
                    continue
                edges.append({
                    "source": parent["id"], "target": step["id"],
                    "kind": "taken",
                })
                if parent.get("acceptance") and parent["state"] == "failed":
                    edges[-1]["label"] = "验收失败"
                elif step.get("repair") and not parent.get("repair"):
                    edges[-1]["label"] = "返工"
                elif step.get("acceptance") and step["title"].endswith("修复后复验"):
                    edges[-1]["label"] = "复验"
                elif step.get("phase") == "project_review_clarify":
                    edges[-1]["label"] = "需要用户决定"
                elif pair in REWORK_ROUTES:
                    edges[-1]["label"] = "返工"
        previous = last
        if group["title"] == "项目构建" and build_plan:
            files = {step["file"]: step for step in steps if step.get("file") and not step.get("repair")}
            for entry in build_plan.files:
                for dependency in entry.dependencies:
                    if dependency in files and entry.path in files:
                        edges.append({
                            "source": files[dependency]["id"], "target": files[entry.path]["id"],
                            "kind": "dependency",
                        })
    return edges


def add_stop(steps, board, title):
    if (not board.decisions or not steps or board.decisions[-1].kind != "stop"
            or board.stop_reason != "用户选择结束当前讨论并保留结果。"):
        return
    phase = steps[-1].get("phase")
    if phase:
        steps.append({
            **node(title, "stopped", timestamp=board.decisions[-1].answered_at),
            "stop_from": phase,
        })


def stages(store, run, *, build=False, starts_with_frame=False):
    current = run["stage"]
    state = EXECUTION_STATES[run["status"]]
    if run["cancel"]:
        state = "stopped"
    events = store.activities(run["id"])
    calls_by_stage = defaultdict(list)
    for call in store.call_log(run["id"]):
        calls_by_stage[call["task"].partition(":")[0]].append(call)
    result = []
    active_stage = None
    preparing_report = False
    if starts_with_frame and run["status"] != "queued":
        # Newly created runs already have stage=frame, so set_stage may have no
        # transition to record when a deliberation really starts there.
        first_phase = next((event["stage"] or STAGE_BY_LABEL.get(event["detail"])
                            for event in events if event["kind"] == "stage"
                            or event["detail"] in STAGE_BY_LABEL), None)
        if (current == "frame" or first_phase in {"diverge", "problem_explore"}) and not any(
            event["stage"] == "frame" and event["kind"] == "stage" for event in events
        ):
            result.append(("frame", phase_node("frame", timestamp=run["started"] or run["created"])))
            active_stage = "frame"
    for index, event in enumerate(events):
        kind = event["kind"]
        phase = event["stage"]
        if kind == "stage" or (kind is None and phase is None):
            phase = phase or STAGE_BY_LABEL.get(event["detail"])
            if phase and phase != active_stage:
                # Skip the preliminary report marker when chapter generation immediately follows.
                next_event = events[index + 1] if index + 1 < len(events) else {}
                next_stage = next_event.get("stage") or STAGE_BY_LABEL.get(next_event.get("detail"))
                preparing_report = phase == "technical_report" and (
                    (next_stage or "").startswith("report_")
                    or (state == "running" and current == phase and active_stage != "report_review")
                )
                if preparing_report:
                    active_stage = phase
                    continue
                if not build or phase.startswith("project_"):
                    result.append((phase, phase_node(
                        phase, "visited", timestamp=event["created"],
                    )))
                active_stage = phase
        elif build and kind == "plan" and result and result[-1][0] == phase:
            result[-1][1]["detail"] = event["detail"]
        elif build and kind in {"file", "file_repair", "check", "review", "acceptance"}:
            title = event["subject"] or event["detail"]
            if kind == "file_repair":
                title = f"修订 {title}"
            step_state = EVENT_STATES.get(event["state"], "visited")
            step = node(title, step_state, detail=event["detail"],
                        timestamp=event["created"], duration=event["elapsed"])
            if kind in {"file", "file_repair"}:
                step.update(file=event["subject"], repair=kind == "file_repair")
            if kind == "acceptance":
                step["acceptance"] = True
            if kind == "review" and event["subject"]:
                step["title"] = f"源码审查 · {title}"
            if (result and result[-1][1]["title"] == step["title"]
                    and result[-1][1]["state"] == "running"):
                step["time"] = result[-1][1]["time"]
                result[-1] = (phase, step)
            elif event["elapsed"] is not None:
                step["time"] -= event["elapsed"]
                result.append((phase, step))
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
        if (state in {"running", "waiting", "failed", "stopped"} and current in STAGES
                and current != "frame"
                and not preparing_report):
            if not build or current.startswith("project_"):
                result.append((current, phase_node(
                    current, state, detail=run["error"] or "", timestamp=run["started"],
                )))

    phase_counts = Counter(phase for phase, step in result if step.get("phase"))
    for index, (phase, step) in enumerate(result):
        if step["state"] == "running":
            if index == len(result) - 1 and phase == current and state == "running":
                since = step["time"] if step["time"] is not None else run["started"]
                if since is not None:
                    step["running_since"] = max(since, run["started"] or since)
            else:
                step["state"] = "stopped"
        # Build phases may include multiple files or review rounds. Their request log
        # has no per-file attribution, so attach calls only to an unambiguous stage.
        calls = calls_by_stage[phase] if step.get("phase") and phase_counts[phase] == 1 else []
        if calls and phase not in {"project_file", "diverge"}:
            step["calls"] = [call_summary(call) for call in calls]
        if step["duration"] is None and "running_since" not in step:
            next_phase = result[index + 1] if index + 1 < len(result) else None
            if (step.get("phase") and next_phase and next_phase[0] != phase
                    and next_phase[1]["time"] is not None and step["time"] is not None):
                step["duration"] = max(0, next_phase[1]["time"] - step["time"])
            elif calls and any(call["elapsed"] is not None for call in calls):
                step["duration"] = sum(call["elapsed"] or 0 for call in calls)
    return result


def attach_dialogue(store, run_id, steps):
    by_phase = defaultdict(list)
    for entry in store.chat_messages(run_id):
        parts = entry["request_id"].split(":")
        if len(parts) >= 4 and entry["kind"] in {"user", "question"}:
            by_phase[parts[2]].append({"kind": entry["kind"], "content": entry["content"]})
    last_occurrence = {step["phase"]: step for step in steps if "phase" in step}
    for phase, step in last_occurrence.items():
        if by_phase[phase]:
            step["dialogue"] = by_phase[phase]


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

    if build and report_run:
        config = RunConfig.model_validate_json(report_run["config"])
    report = [node(
        "导入设计规格" if config.workflow_mode == "planning" else "提交软件想法",
        "completed",
        detail=(
            f"{board.idea}\n设计规格附件：{board.design_reference.name}"
            if board.design_reference else board.idea
        ),
        timestamp=report_run["created"] if report_run else None,
    )]
    starts_with_frame = config.workflow_mode == "full" or (
        config.workflow_mode == "legacy" and not config.technical_mode
    )
    report_stages = stages(store, report_run, starts_with_frame=starts_with_frame) if report_run else []
    if report_run:
        attach_dialogue(store, report_run["id"], [step for _, step in report_stages])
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
        if report_run and not build:
            add_stop(report, board, "结束讨论并保留结果")
    report = expand_divergence(store, report_run, report)

    if build or board.technical_report:
        build_run = run if build else store.latest_project_build(run["id"], run["revision"])
    else:
        build_run = None
    if config.workflow_mode == "full":
        split = next((index for index, step in enumerate(report)
                      if step.get("phase") in PLANNING_STEPS), len(report))
    else:
        split = len(report)
    groups = [{"title": "方案设计", "nodes": report[:split]}]
    if split < len(report):
        groups.append({"title": "技术编排", "nodes": report[split:]})
    build_plan = None
    if build_run:
        from assignment3.project import Plan

        build_board = board if build else store.board(build_run["id"], build_run["revision"])
        construction = [node("确认方案并开始构建", "completed", timestamp=build_run["created"])]
        construction.extend(step for _, step in stages(store, build_run, build=True))
        attach_dialogue(store, build_run["id"], construction)
        stop_title = ("停止并保留构建记录"
                      if construction[-1].get("phase") == "project_review_clarify" else "停止构建")
        add_stop(construction, build_board, stop_title)
        plans = store.cached_phase(build_run["id"], "project_plan")
        if plans:
            try:
                build_plan = Plan.model_validate_json(plans[0][1])
            except ValueError:
                build_plan = None
        if build_plan:
            entries = {entry.path: entry for entry in build_plan.files}
            for step in construction:
                if entry := entries.get(step.get("file")):
                    step["purpose"] = entry.purpose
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
        groups.append({"title": "项目构建", "nodes": construction})
    for group in groups:
        for step in group["nodes"]:
            step["group"] = group["title"]
    return {
        "id": build.source_run_id if build else run["id"],
        "groups": groups, "edges": graph_edges(groups, build_plan=build_plan),
    }


def render_workflow_canvas():
    st.html(Path(__file__).with_name("flow_canvas.html"), unsafe_allow_javascript=True)


def render_workflow_data(store, run, board, config):
    graph = workflow_graph(store, run, board, config)
    data = escape(json.dumps(graph, ensure_ascii=False), quote=True)
    st.html(f'<span data-workflow-snapshot="{data}" hidden></span>')

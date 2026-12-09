from __future__ import annotations

import json
from collections import Counter, defaultdict
from functools import lru_cache
from html import escape
from pathlib import Path

import streamlit as st

from integration.presentation import CALL_STATUS, STAGES
from integration.schemas import ROLE_NAMES

REPORT_STEPS = (
    "design_probe", "design_clarify", "report_scope", "report_architecture",
    "report_delivery", "report_tests", "report_review", "technical_report",
)
BUILD_STEPS = (
    "project_probe", "project_clarify", "project_plan", "project_file",
    "project_review", "project_verify", "project_build",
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


def phase_node(phase, state="pending", **kwargs):
    return {**node(STAGES.get(phase, phase), state, **kwargs), "phase": phase}


@lru_cache(maxsize=1)
def workflow_routes():
    from integration.workflow import Workshop

    graph = Workshop(None, None).build(None).get_graph()
    return tuple(
        (edge.source, edge.target, edge.conditional)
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
        for role, name in ROLE_NAMES.items():
            attempts = calls[role] if rounds == 1 else []
            status = attempts[-1]["status"] if attempts else None
            state = {
                "ok": "completed",
                "pending": "running" if run["status"] == "running" else "stopped",
                "unknown": "stopped",
            }.get(status, "failed" if attempts else "pending")
            if joined:
                state = "completed"
            expanded.append({
                **node(f"{name} · 独立构思", state, timestamp=step["time"],
                       duration=sum(a["elapsed"] or 0 for a in attempts) if attempts else None),
                "phase": f"diverge_{role}", "parallel": "diverge",
            })
    if expanded[-1].get("parallel") == "diverge":
        expanded.append(phase_node("cluster"))
    return expanded


BUILD_ALTERNATIVES = (
    ("project_clarify", None, "停止构建", "用户选择停止"),
    ("project_review_clarify", None, "停止并保留构建记录", "用户选择停止"),
    ("project_review", "project_verify", "修订文件并复审", "审查发现问题"),
    ("project_review", "project_verify", "确认取舍后修订并复审", "需要用户决定"),
    ("project_verify", "project_build", "定位失败、修复并复验", "验收失败"),
)
PROPOSAL_ALTERNATIVES = (
    ("design_clarify", None, "结束讨论并保留结果", "用户选择停止"),
    ("signoff", "signoff", "修订推荐方案", "需修改"),
    ("proposal_confirm", None, "按用户意见重新论证", "需要修改方案"),
    ("proposal_confirm", "convergence_check", "提交证据后复核修订", "有新证据"),
)
REWORK_ROUTES = {
    ("problem_gate", "problem_explore"), ("requirements_confirm", "requirements_spec"),
    ("design_confirm", "engineering_design"), ("plan_review", "task_decompose"),
    ("plan_confirm", "task_decompose"), ("convergence_check", "respond"),
    ("divergence_gate", "supplement_divergence"), ("signoff", "revise"),
    ("proposal_confirm", "reopen_discussion"), ("proposal_confirm", "review_revision"),
}


def graph_edges(groups, *, build_plan=None):
    routes = workflow_routes()
    topology = {(source, target) for source, target, _ in routes}
    edges = []
    previous = []
    for section, group in enumerate(groups):
        occurrences = Counter()
        for step in group["nodes"]:
            key = step.get("file") or step.get("phase") or step["title"]
            occurrences[key] += 1
            step["id"] = f"{section}:{key}:{occurrences[key]}"
        steps = group["nodes"]
        visible = {step.get("phase"): step for step in steps if step.get("phase")}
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
                    "kind": "taken" if parent["state"] != "pending" and step["state"] != "pending"
                    else "possible",
                })
                if parent.get("acceptance") and parent["state"] == "failed":
                    edges[-1]["label"] = "验收失败"
                elif step.get("repair") and not parent.get("repair"):
                    edges[-1]["label"] = "返工"
                elif step["title"] == "修复后复验":
                    edges[-1]["label"] = "复验"
                elif step.get("phase") == "project_review_clarify":
                    edges[-1]["label"] = "需要用户决定"
                elif pair in REWORK_ROUTES:
                    edges[-1]["label"] = "返工"
        previous = last
        if section == 0:
            drawn = {(edge["source"], edge["target"]) for edge in edges}
            for source, target, conditional in routes:
                if not conditional or source == target or source not in visible or target not in visible:
                    continue
                # Report generation expands the technical_report node into its recorded chapters.
                if target == "technical_report" and "report_scope" in visible:
                    continue
                # Exploration and direct divergence are different workflow configurations.
                if source == "frame" and "problem_explore" in visible and target.startswith("diverge_"):
                    continue
                pair = (visible[source]["id"], visible[target]["id"])
                if pair not in drawn:
                    edge = {"source": pair[0], "target": pair[1], "kind": "possible"}
                    if (source, target) in REWORK_ROUTES:
                        edge["label"] = "需修改"
                    edges.append(edge)
            connect_alternatives(steps, edges, PROPOSAL_ALTERNATIVES)
        if section == 1 and build_plan:
            files = {step["file"]: step for step in steps if step.get("file") and not step.get("repair")}
            for entry in build_plan.files:
                for dependency in entry.dependencies:
                    if dependency in files and entry.path in files:
                        edges.append({
                            "source": files[dependency]["id"], "target": files[entry.path]["id"],
                            "kind": "dependency",
                        })
        if section == 1:
            append_build_branches(steps, visible, edges)
    return edges


def connect_alternatives(steps, edges, alternatives):
    for source, target, title, label in alternatives:
        parent = next((step for step in steps if step.get("phase") == source), None)
        if parent is None:
            continue
        if any(step.get("stop_from") == source and not target for step in steps):
            continue
        if title in {step["title"] for step in steps}:
            continue
        branch = {
            **node(title, "pending"),
            "id": f"alternative-{title}", "branch_of": parent["id"],
        }
        steps.append(branch)
        edges.append({"source": parent["id"], "target": branch["id"], "kind": "possible",
                      "label": label})
        if target is None:
            continue
        destination = next((step for step in steps[steps.index(parent):]
                            if step.get("phase") == target), None)
        if destination:
            edges.append({"source": branch["id"], "target": destination["id"], "kind": "possible"})


def append_build_branches(steps, visible, edges):
    first_verify = next((i for i, step in enumerate(steps)
                         if step.get("phase") == "project_verify"), len(steps))
    observed = {
        "审查发现问题": any(step.get("repair") for step in steps[:first_verify]),
        "需要用户决定": "project_review_clarify" in visible,
        "验收失败": "project_runtime_repair" in visible,
    }
    connect_alternatives(steps, edges, (
        alternative for alternative in BUILD_ALTERNATIVES if not observed.get(alternative[3])
    ))
    for source, target, label, condition in (
        ("project_review", "project_verify", "无需修订", "审查发现问题"),
        ("project_verify", "project_build", "通过或未启用本机验收", "验收失败"),
    ):
        destination = next((step for step in steps if step.get("phase") == target), None)
        if observed[condition] and destination:
            origin = next(step for step in steps if step.get("phase") == source)
            edges.append({"source": origin["id"], "target": destination["id"],
                          "kind": "possible", "label": label})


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
    preparing_report = False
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
                    calls = calls_by_stage.get(phase, [])
                    detail = "\n".join(
                        f"{ROLE_NAMES.get(call['role'], call['role'])} · "
                        f"{CALL_STATUS.get(call['status'], call['status'])}"
                        + (f" · {call['diagnostic']}" if call["diagnostic"] else "")
                        for call in calls
                    )
                    duration = sum(call["elapsed"] or 0 for call in calls) if calls else None
                    result.append((phase, phase_node(
                        phase, "visited", detail=detail,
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
            if kind in {"file", "file_repair"}:
                step.update(file=event["subject"], repair=kind == "file_repair")
            if kind == "acceptance":
                step["acceptance"] = True
            if kind == "review" and event["subject"]:
                step["title"] = f"源码审查 · {title}"
            if kind == "delivery":
                # The artifact details are shown on the delivery node.
                continue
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
        if (state in {"running", "waiting", "failed", "stopped"} and current in STAGES
                and not preparing_report):
            if not build or current.startswith("project_"):
                result.append((current, phase_node(current, state, detail=run["error"] or "")))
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
        if report_run and not build:
            add_stop(report, board, "结束讨论并保留结果")
        if config.technical_mode and config.workflow_mode == "legacy":
            visited = {phase for phase, _ in report_stages}
            last = max((i for i, phase in enumerate(REPORT_STEPS) if phase in visited), default=-1)
            report.extend(phase_node(phase) for phase in REPORT_STEPS[last + 1:]
                          if phase != "technical_report")
    report = expand_divergence(store, report_run, report)

    if build or (board.technical_report and config.workflow_mode == "legacy"):
        build_run = run if build else store.latest_project_build(run["id"], run["revision"])
    else:
        build_run = None
    groups = [{"title": "方案设计", "nodes": report}]
    build_plan = None
    if build_run:
        from assignment3.project import Plan

        build_board = board if build else store.board(build_run["id"], build_run["revision"])
        construction = [node("确认方案并开始构建", "completed", timestamp=build_run["created"])]
        construction.extend(step for _, step in stages(store, build_run, build=True))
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
            generated = {step["file"] for step in construction if step.get("file")
                         and not step.get("repair")}
            construction.extend({
                **node(entry.path, "pending", detail=entry.purpose), "file": entry.path,
            } for entry in build_plan.files if entry.path not in generated)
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
        else:
            visited = {step.get("phase") for step in construction}
            last = max((i for i, phase in enumerate(BUILD_STEPS) if phase in visited), default=-1)
            construction.extend(phase_node(phase) for phase in BUILD_STEPS[last + 1:])
        groups.append({"title": "项目构建", "nodes": construction})
    elif board.technical_report and config.workflow_mode == "legacy":
        groups.append({"title": "项目构建", "nodes": [node("确认方案并开始构建", "pending")]})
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

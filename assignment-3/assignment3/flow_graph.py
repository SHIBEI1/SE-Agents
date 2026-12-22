from __future__ import annotations

import json
from collections import Counter, defaultdict
from functools import lru_cache
from html import escape
from pathlib import Path

import streamlit as st

from integration.planning import schedule
from integration.presentation import CALL_STATUS, STAGES, decision_text
from integration.schemas import ROLE_NAMES, RunConfig
from integration.secret_guard import redact_secrets

REPORT_STEPS = (
    "design_probe",
    "design_clarify",
    "report_scope",
    "report_architecture",
    "report_delivery",
    "report_tests",
    "report_review",
    "technical_report",
)
PLANNING_STEPS = {"task_decompose", "plan_review", "plan_repair", "plan_confirm", "orchestrate"}
STAGE_BY_LABEL = {label: key for key, label in STAGES.items()}
EXECUTION_STATES = {
    "queued": "pending",
    "running": "running",
    "waiting_input": "waiting",
    "completed": "completed",
    "partial": "warning",
    "failed": "failed",
    "cancelled": "stopped",
    "interrupted": "stopped",
}
EVENT_STATES = {
    "completed": "completed",
    "passed": "completed",
    "failed": "failed",
    "needs_review": "warning",
    "not_run": "skipped",
    "running": "running",
}


def node(title, state, *, detail="", timestamp=None, duration=None):
    return {
        "title": title,
        "state": state,
        "detail": detail,
        "time": timestamp,
        "duration": duration,
    }


def phase_node(phase, state="visited", **kwargs):
    return {**node(STAGES.get(phase, phase), state, **kwargs), "phase": phase}


def call_summary(call):
    usage = json.loads(call.get("usage") or "{}") or {}
    return {
        "phase": call["task"].partition(":")[0],
        "subject": call.get("subject"),
        "span_id": call.get("span_id"),
        "model": call.get("model"),
        "started_at": call.get("started_at"),
        "finished_at": call.get("finished_at"),
        "tokens": call["tokens"],
        "tokens_in": usage.get("prompt_tokens") or 0,
        "tokens_out": usage.get("completion_tokens") or 0,
        "cached_tokens": call.get("cached_tokens", 0),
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
        for edge in graph.edges
        if not edge.source.startswith("__") and not edge.target.startswith("__")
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
            attempts = [
                call
                for call in calls[role]
                if (
                    call.get("span_id") == step.get("span_id")
                    if call.get("span_id")
                    else rounds == 1
                )
            ]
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
                **node(
                    f"{name} · 独立构思",
                    state,
                    timestamp=step["time"],
                    duration=sum(a["elapsed"] or 0 for a in attempts) if attempts else None,
                ),
                "revision": step.get("revision"),
                "span_id": step.get("span_id"),
                "phase": f"diverge_{role}",
                "parallel": "diverge",
                "calls": [call_summary(call) for call in attempts],
            }
            if state == "running":
                branch["running_since"] = step.get("running_since")
            branches.append(branch)
        expanded.extend(branches or [step])
    return expanded


REWORK_ROUTES = {
    ("problem_gate", "problem_explore"),
    ("requirements_confirm", "requirements_spec"),
    ("design_confirm", "engineering_design"),
    ("plan_review", "task_decompose"),
    ("plan_confirm", "task_decompose"),
    ("convergence_check", "respond"),
    ("plan_review", "plan_repair"),
    ("plan_confirm", "plan_repair"),
    ("divergence_gate", "supplement_divergence"),
    ("signoff", "revise"),
    ("proposal_confirm", "reopen_discussion"),
    ("proposal_confirm", "review_revision"),
}


def _edge_label(parent, step):
    if parent.get("acceptance") and parent["state"] == "failed":
        return "验收失败"
    if step.get("repair") and not parent.get("repair"):
        return "返工"
    if step.get("acceptance") and step["title"].endswith("修复后复验"):
        return "复验"
    if step.get("phase") == "project_review_clarify":
        return "需要用户决定"
    if (parent.get("phase"), step.get("phase")) in REWORK_ROUTES:
        return "返工"
    return None


def _route_edges(steps, previous, edges, topology):
    last = []
    for step in steps:
        stop = step.get("stop_from")
        branch = next((s for s in last if stop and s.get("phase") == stop), None)
        if branch:
            step["branch_of"] = branch["id"]
            edges.append(
                dict(source=branch["id"], target=step["id"], kind="taken", label="用户选择停止")
            )
            continue
        if step.get("parallel") and last and last[0].get("parallel") == step["parallel"]:
            last.append(step)
        else:
            previous = last or previous
            last = [step]
        for parent in previous:
            pair = (parent.get("phase"), step.get("phase"))
            if (parent.get("parallel") or step.get("parallel")) and pair not in topology:
                continue
            edge = dict(source=parent["id"], target=step["id"], kind="taken")
            if label := _edge_label(parent, step):
                edge["label"] = label
                step["rework"] = label in {"返工", "复验", "验收失败"}
            edges.append(edge)
    return last or previous


def _dependencies(steps, build_plan, anchors):
    tasks = {s["task_id"]: s for s in steps if "task_id" in s}
    for step in tasks.values():
        if not step["depends_on"]:
            for parent in anchors:
                yield dict(source=parent["id"], target=step["id"], kind="plan")
        for key in step["depends_on"]:
            if key in tasks:
                yield dict(
                    source=tasks[key]["id"],
                    target=step["id"],
                    kind="dependency",
                    critical=step["critical"] and tasks[key]["critical"],
                )
    if build_plan:
        files = {s["file"]: s for s in steps if s.get("file") and not s.get("repair")}
        for entry in build_plan.files:
            for key in entry.dependencies:
                if key in files and entry.path in files:
                    yield dict(
                        source=files[key]["id"], target=files[entry.path]["id"], kind="dependency"
                    )


def graph_edges(groups, *, build_plan=None):
    topology = set(workflow_routes())
    edges, previous = [], []
    for section, group in enumerate(groups):
        occurrences = Counter()
        steps = group["nodes"]
        for step in steps:
            key = step.get("file") or step.get("phase") or step["title"]
            occurrences[key] += 1
            step["id"] = (
                f"task:{step['task_id']}"
                if "task_id" in step
                else f"{section}:{key}:{occurrences[key]}"
            )
        # A plan is a projection off the recorded route. It never implies that
        # tasks ran serially or that the build waited on their acceptance.
        route = [s for s in steps if "task_id" not in s]
        previous = _route_edges(route, previous, edges, topology)
        edges.extend(_dependencies(steps, build_plan, previous))
    return edges


def add_stop(steps, board, title):
    if (
        not board.decisions
        or not steps
        or board.decisions[-1].kind != "stop"
        or board.stop_reason != "用户选择结束当前讨论并保留结果。"
    ):
        return
    phase = steps[-1].get("phase")
    if phase:
        steps.append(
            {
                **node(title, "stopped", timestamp=board.decisions[-1].answered_at),
                "stop_from": phase,
            }
        )


def _initial_frame(events, run, starts_with_frame):
    if not starts_with_frame or run["status"] == "queued":
        return []
    phases = [
        e["stage"] or STAGE_BY_LABEL.get(e["detail"])
        for e in events
        if e["kind"] == "stage" or e["detail"] in STAGE_BY_LABEL
    ]
    if "frame" not in phases and (
        run["stage"] == "frame" or phases[:1] in (["diverge"], ["problem_explore"])
    ):
        return [("frame", phase_node("frame", timestamp=run["started"] or run["created"]))]
    return []


def _build_event(result, event):
    phase, kind = event["stage"], event["kind"]
    if kind == "plan" and result and result[-1][0] == phase:
        result[-1][1]["detail"] = event["detail"]
    if kind not in {"file", "file_repair", "check", "review", "acceptance"}:
        return
    title = event["subject"] or event["detail"]
    if kind == "file_repair":
        title = f"修订 {title}"
    if kind == "review" and event["subject"]:
        title = f"源码审查 · {title}"
    step = node(
        title,
        EVENT_STATES.get(event["state"], "visited"),
        detail=event["detail"],
        timestamp=event["created"],
        duration=event["elapsed"],
    )
    step.update(revision=event["revision"], span_id=event["span_id"])
    if kind in {"file", "file_repair"}:
        step.update(file=event["subject"], repair=kind == "file_repair")
    if kind == "acceptance":
        step["acceptance"] = True
    if result and result[-1][1]["title"] == title and result[-1][1]["state"] == "running":
        prior = result.pop()[1]
        step.update(time=prior["time"], span_id=prior["span_id"])
    elif event["elapsed"] is not None:
        step["time"] -= event["elapsed"]
    result.append((phase, step))


def _recorded(events, result, build, current, state):
    active = result[-1][0] if result else None
    preparing = False
    for index, event in enumerate(events):
        if event["kind"] != "stage" and (event["kind"] or event["stage"]):
            if build:
                _build_event(result, event)
            continue
        phase = event["stage"] or STAGE_BY_LABEL.get(event["detail"])
        if not phase or phase == active:
            continue
        following = events[index + 1] if index + 1 < len(events) else {}
        next_stage = following.get("stage") or STAGE_BY_LABEL.get(following.get("detail"))
        preparing = phase == "technical_report" and (
            (next_stage or "").startswith("report_")
            or (state == "running" and current == phase and active != "report_review")
        )
        active = phase
        if not preparing and (not build or phase.startswith("project_")):
            step = phase_node(phase, timestamp=event["created"])
            step.update(revision=event["revision"], span_id=event["span_id"])
            result.append((phase, step))
    return preparing


def _current(result, run, state, build, preparing):
    current = run["stage"]
    step = next((s for phase, s in reversed(result) if phase == current), None)
    if step:
        if step["state"] not in {"visited", "running"}:
            return
        if state in {"failed", "stopped"}:
            step.update(state=state, detail=run["error"] or step["detail"])
        elif state in {"waiting", "running"}:
            step["state"] = state
    elif (
        state in {"running", "waiting", "failed", "stopped"}
        and current in STAGES
        and current != "frame"
        and not preparing
        and (not build or current.startswith("project_"))
    ):
        result.append(
            (
                current,
                phase_node(current, state, detail=run["error"] or "", timestamp=run["started"]),
            )
        )


def _timing(step, following, run, calls):
    if step["state"] == "running":
        if not following and run["status"] == "running":
            since = step["time"] or run["started"]
            if since is not None:
                step["running_since"] = max(since, run["started"] or since)
        else:
            step["state"] = "stopped"
    if step["duration"] is not None or "running_since" in step:
        return
    if (
        step.get("phase")
        and following
        and following[0] != step["phase"]
        and following[1]["time"] is not None
        and step["time"] is not None
    ):
        step["duration"] = max(0, following[1]["time"] - step["time"])
    elif any(call["elapsed"] is not None for call in calls):
        step["duration"] = sum(call["elapsed"] or 0 for call in calls)


def _attribute(result, run, calls):
    phases = Counter(s.get("phase") for _, s in result)
    spans = {s["span_id"] for _, s in result if s.get("span_id")}
    by_span, by_phase = defaultdict(list), defaultdict(list)
    for call in calls:
        if call["span_id"] in spans:
            by_span[call["span_id"]].append(call)
        else:
            by_phase[call["task"].partition(":")[0]].append(call)
    for index, (phase, step) in enumerate(result):
        attempts = by_span[step.get("span_id")].copy()
        if step.get("phase") and phases[phase] == 1:
            attempts.extend(by_phase[phase])
        if attempts and phase != "diverge":
            step["calls"] = [call_summary(call) for call in attempts]
        following = result[index + 1] if index + 1 < len(result) else None
        _timing(step, following, run, attempts)


def stages(store, run, *, build=False, starts_with_frame=False):
    state = "stopped" if run["cancel"] else EXECUTION_STATES[run["status"]]
    events = store.activities(run["id"])
    result = _initial_frame(events, run, starts_with_frame)
    preparing = _recorded(events, result, build, run["stage"], state)
    _current(result, run, state, build, preparing)
    _attribute(result, run, store.call_log(run["id"], include_cached=True))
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


def _source(store, run, board, config):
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
    return report_run, config


def _report(store, report_run, board, config):
    build = board.project_build
    report = [
        node(
            "导入设计规格" if config.workflow_mode == "planning" else "提交软件想法",
            "completed",
            detail=(
                f"{board.idea}\n设计规格附件：{board.design_reference.name}"
                if board.design_reference
                else board.idea
            ),
            timestamp=report_run["created"] if report_run else None,
        )
    ]
    starts_with_frame = config.workflow_mode == "full" or (
        config.workflow_mode == "legacy" and not config.technical_mode
    )
    report_stages = (
        stages(store, report_run, starts_with_frame=starts_with_frame) if report_run else []
    )
    if report_run:
        attach_dialogue(store, report_run["id"], [step for _, step in report_stages])
    if board.technical_report:
        for phase, step in report_stages:
            if phase in REPORT_STEPS and step["state"] == "visited":
                step["state"] = "completed"
    if board.technical_report:
        status = (
            "warning"
            if (build.source_report_partial if build else (board.outcome == "partial"))
            else "completed"
        )
        published = node(
            "项目方案已生成", status, detail="\n".join(board.technical_report.sections)
        )
        for phase, step in report_stages:
            report.append(step)
            if phase == "technical_report" and published:
                report.append(published)
                published = None
        if published:
            report.append(published)
    elif board.proposal and not any(phase == "technical_report" for phase, _ in report_stages):
        report.extend(step for _, step in report_stages)
        report.append(
            node("推荐方案已生成", "completed", detail="\n".join(board.proposal.sections))
        )
    else:
        report.extend(step for _, step in report_stages)
        if report_run and not build:
            add_stop(report, board, "结束讨论并保留结果")
    report = expand_divergence(store, report_run, report)

    return report


def _construction(store, build_run, build_board):
    from assignment3.project import Plan

    construction = [node("确认方案并开始构建", "completed", timestamp=build_run["created"])]
    construction.extend(step for _, step in stages(store, build_run, build=True))
    attach_dialogue(store, build_run["id"], construction)
    stop_title = (
        "停止并保留构建记录"
        if construction[-1].get("phase") == "project_review_clarify"
        else "停止构建"
    )
    add_stop(construction, build_board, stop_title)
    build_plan = None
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
        construction.append(
            node(
                "交付项目",
                "completed"
                if acceptance and acceptance.status == "passed" and not result.review_notes
                else "warning",
                detail=f"已写入 {len(result.files)} 个文件。"
                + (acceptance.summary if acceptance else "")
                + ("\n" + "\n".join(result.review_notes) if result.review_notes else ""),
            )
        )
    _decisions(
        construction,
        [d for d in build_board.decisions if d.kind.startswith("project_") or d.kind == "stop"],
    )
    return construction, build_plan


def _decisions(steps, decisions):
    for item in decisions:
        if item.actor != "human":
            continue
        matches = [s for s in steps if s.get("phase") == item.kind]
        prior = [s for s in matches if (s.get("time") or 0) <= item.answered_at]
        if not prior and not matches:
            prior = [
                s for s in steps if s.get("time") is not None and s["time"] <= item.answered_at
            ]
        target = (prior or matches or steps)[-1]
        target.setdefault("decisions", []).append(
            dict(
                id=item.id,
                kind=item.kind,
                time=item.answered_at,
                answer=decision_text(item),
                reason=item.reason,
            )
        )


def _schedule_rows(engineering, tasks):
    rows = [r.model_dump() for r in engineering.schedule_rows]
    if rows and set(tasks) == {r["task_id"] for r in rows}:
        return rows
    try:
        return schedule(engineering.plan, engineering.max_parallel)
    except ValueError as error:
        # Keep a rejected draft inspectable even when no valid schedule exists.
        return [dict(task_id=key, batch=0, critical=False, error=str(error)) for key in tasks]


def _task_nodes(engineering, revision, calls):
    if not engineering or not engineering.plan:
        return []
    tasks = {t.id: t for t in engineering.plan.tasks}
    rows = _schedule_rows(engineering, tasks)
    nodes = []
    for row in sorted(rows, key=lambda r: r["batch"]):
        task = tasks[row["task_id"]]
        progress = engineering.tasks.get(task.id)
        state = progress.status if progress else "pending"
        attempts = [
            c
            for c in calls
            if c.get("subject") == task.id
            and c["task"].partition(":")[0] in {"task_execute", "task_review"}
        ]
        step = node(
            f"{task.id} · {task.title}",
            state,
            detail="\n".join(
                [task.owner, *task.done_criteria, progress.reason if progress else ""]
            ),
            duration=sum(c["elapsed"] or 0 for c in attempts) if attempts else None,
        )
        step.update(
            task_id=task.id,
            depends_on=task.depends_on,
            critical=row["critical"],
            batch=row["batch"],
            revision=revision,
            schedule=row,
            time=next((c["started_at"] for c in attempts if c["started_at"]), None),
            calls=[call_summary(c) for c in attempts],
        )
        nodes.append(step)
    return nodes


def _groups(store, source, board, config):
    report = _report(store, source, board, config)
    original = (
        store.board(source["id"], source["revision"]) if board.project_build and source else board
    )
    if source:
        _decisions(report, original.decisions)
    split = next(
        (i for i, step in enumerate(report) if step.get("phase") in PLANNING_STEPS), len(report)
    )
    if config.workflow_mode == "planning":
        split = 0
    groups = [{"title": "方案设计", "nodes": report[:split]}] if split else []
    calls = store.call_log(source["id"], include_cached=True) if source else []
    revision = source["revision"] if source else board.project_build.source_revision
    tasks = _task_nodes(original.engineering, revision, calls)
    if report[split:] or tasks:
        groups.append({"title": "技术编排", "nodes": report[split:] + tasks})
    return groups


def _metrics(group):
    for step in group["nodes"]:
        step["group"] = group["title"]
        calls = step.get("calls", [])
        for key in ("tokens", "tokens_in", "tokens_out", "cached_tokens"):
            step[key] = sum(c.get(key) or 0 for c in calls)
        step["exception"] = bool(
            step["state"] in {"failed", "blocked", "warning", "stopped"}
            or step.get("schedule", {}).get("error")
            or any(c["detail"] for c in calls)
        )


def workflow_graph(store, run, board, config):
    source, config = _source(store, run, board, config)
    groups = _groups(store, source, board, config)
    build = board.project_build
    build_run = run if build else store.latest_project_build(run["id"], run["revision"])
    build_plan = None
    if build_run:
        build_board = board if build else store.board(build_run["id"], build_run["revision"])
        construction, build_plan = _construction(store, build_run, build_board)
        groups.append({"title": "项目构建", "nodes": construction})
    for group in groups:
        _metrics(group)
    return {
        "id": build.source_run_id if build else run["id"],
        "groups": groups,
        "edges": graph_edges(groups, build_plan=build_plan),
    }


def render_workflow_canvas():
    st.html(Path(__file__).with_name("flow_canvas.html"), unsafe_allow_javascript=True)


def render_workflow_data(store, run, board, config):
    graph = workflow_graph(store, run, board, config)
    data = escape(redact_secrets(json.dumps(graph, ensure_ascii=False)), quote=True)
    st.html(f'<span data-workflow-snapshot="{data}" hidden></span>')

"""Read source and build records without replaying workflow actions."""

import json
import time

from integration.acceptance import trace_matrix
from integration.presentation import STAGES
from integration.storage import Store

from .postmortem import build_postmortem
from .schema import SpanRecord, WorkflowTraceBundle

PLANNING = {"plan_review", "plan_confirm", "plan_repair", "orchestrate", "import_spec"}


def _group(stage, build):
    if build or stage.startswith("project_"):
        return "Build"
    return "A2" if stage.startswith("task_") or stage in PLANNING else "A1"


def _event_spans(run, events, build):
    spans = {}
    stage = None
    for i, event in enumerate(events):
        key = event["span_id"] or f"{run['id']}:event:{i}"
        event["span_id"] = key
        name = event["stage"] or "unknown"
        end = event["created"]
        if event["kind"] == "stage":
            if stage and stage.finished_at is None:
                stage.finished_at = end
                stage.state = "completed"
        elif stage and event["state"] == "waiting_input":
            stage.finished_at = end
            stage.state = "waiting_input"
        if key not in spans:
            spans[key] = SpanRecord(
                run_id=run["id"],
                span_id=key,
                parent_span_id=event["parent_span_id"],
                group=_group(name, build),
                stage=name,
                title=event["subject"] or event["detail"],
                revision=event["revision"],
                state=event["state"] or "recorded",
                started_at=end - (event["elapsed"] or 0),
                metadata={**event["metadata"], "kind": event["kind"], "subject": event["subject"]},
            )
        span = spans[key]
        if event["kind"] == "stage":
            stage = span
        span.state = event["state"] or "recorded"
        if span.state not in {"running", "started"} or event["kind"] == "run":
            span.finished_at = end
    if stage and stage.finished_at is None:
        stage.state = run["status"]
        if run["status"] == "running":
            stage.duration_s = max(0, time.time() - stage.started_at)
        elif events[-1]["kind"] == "run":
            stage.finished_at = events[-1]["created"]
    return spans


def _attach(spans, run, call, index, build):
    phase = call["task"].partition(":")[0]
    # Old receipts lack a clock. Never guess which parallel file produced them.
    key = call["span_id"] or f"{run['id']}:call:{index}"
    call["span_id"] = key
    if key not in spans:
        spans[key] = SpanRecord(
            run_id=run["id"],
            span_id=key,
            group=_group(phase, build),
            stage=phase,
            title=call["subject"] or STAGES.get(phase, phase),
            state=call["status"],
            started_at=call["started_at"],
            finished_at=call["finished_at"],
            metadata={"kind": "call", "subject": call["subject"]},
        )
    span = spans[key]
    usage = json.loads(call["usage"] or "{}") or {}
    call["tokens_in"] = usage.get("prompt_tokens") or 0
    call["tokens_out"] = usage.get("completion_tokens") or 0
    span.tokens_in += call["tokens_in"]
    span.tokens_out += call["tokens_out"]
    span.cached_tokens += call["cached_tokens"]
    span.calls.append(call)


def _spans(data, build):
    run = data["run_meta"]
    spans = _event_spans(run, data["activities"], build)
    for index, call in enumerate(data["model_calls"]):
        _attach(spans, run, call, index, build)
    for span in spans.values():
        if span.finished_at is None and span.state not in {"running", "started", "pending"}:
            span.finished_at = max(
                (c["finished_at"] for c in span.calls if c["finished_at"]), default=None
            )
        if span.finished_at is not None and span.started_at is not None:
            span.duration_s = max(0, span.finished_at - span.started_at)
        elif not span.duration_s:
            span.duration_s = sum(c["elapsed"] or 0 for c in span.calls)
    return list(spans.values())


def _linked(store, run_id, board, revision):
    if board.project_build:
        source = board.project_build.source_run_id
        # A later source revision may include unrelated tasks and decisions.
        if source != run_id and any(
            r["id"] == source and r["revision"] == board.project_build.source_revision
            for r in store.list_runs()
        ):
            return [source, run_id]
    else:
        latest = store.latest_project_build(run_id, revision)
        if latest:
            return [run_id, latest["id"]]
    return [run_id]


def _run_data(store, identifier):
    data = store.trace_bundle(identifier)
    run = data["run_meta"]
    board = store.board(identifier, run["revision"])
    run["duration_s"] = run["elapsed"]
    if run["started"] and run["status"] == "running":
        run["duration_s"] += max(0, time.time() - run["started"])
    if board.project_build:
        run.update(
            source_run_id=board.project_build.source_run_id,
            source_revision=board.project_build.source_revision,
        )
    run["stop_reason"] = board.stop_reason
    funnel = board.deliberation and board.deliberation.funnel_state
    run["blockers"] = (
        [i.model_dump(mode="json") for i in funnel.issues if i.blocking] if funnel else []
    )
    data["decisions"] = [d.model_dump(mode="json") for d in board.decisions]
    for key in ("activities", "model_calls", "chat_messages", "decisions", "revisions_summary"):
        for item in data[key]:
            item["run_id"] = identifier
    data["spans"] = _spans(data, bool(board.project_build))
    return data, board


def collect_trace(store: Store, run_id: str) -> WorkflowTraceBundle:
    current, board = _run_data(store, run_id)
    ids = _linked(store, run_id, board, current["run_meta"]["revision"])
    runs = [(current, board) if key == run_id else _run_data(store, key) for key in ids]
    meta = dict(current["run_meta"], runs=[data["run_meta"] for data, _ in runs])
    fields = ("activities", "model_calls", "chat_messages", "revisions_summary", "spans")
    if board.project_build:
        meta["source_included"] = len(ids) == 2
    rows = {key: [row for data, _ in runs for row in data[key]] for key in fields}
    # Builds can carry a copy of source decisions.
    decisions = {}
    for data, _ in runs:
        for d in data["decisions"]:
            decisions.setdefault((d["id"], d["kind"], d["answered_at"]), d)
    bundle = WorkflowTraceBundle(
        run_meta=meta,
        decisions=list(decisions.values()),
        trace_matrix=trace_matrix(runs[0][1]),
        **rows,
    )
    bundle.postmortem = build_postmortem(bundle)
    return bundle


def collect_spans(store: Store, run_id: str) -> list[SpanRecord]:
    return collect_trace(store, run_id).spans

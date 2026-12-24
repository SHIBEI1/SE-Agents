"""Aggregate provider attempts once, even when file spans nest under a stage."""

from integration.presentation import STAGES
from integration.secret_guard import protected_export

from .schema import PostMortemReport, WorkflowTraceBundle

# Keep this backend independent of the Streamlit graph renderer.
REWORK_EDGES = {
    ("problem_gate", "problem_explore"),
    ("requirements_confirm", "requirements_spec"),
    ("design_confirm", "engineering_design"),
    ("plan_review", "task_decompose"),
    ("plan_confirm", "task_decompose"),
    ("convergence_check", "respond"),
    ("divergence_gate", "supplement_divergence"),
    ("proposal_confirm", "review_revision"),
}
REWORK = {
    "revise",
    "revise_option",
    "reopen_discussion",
    "plan_repair",
    "scope_repair",
    "revise_feedback_option",
    "revise_feedback_wording",
    "project_runtime_repair",
}


def _rank(bundle, calls):
    stages = {}
    by_id = {(s.run_id, s.span_id): s for s in bundle.spans}
    for span in bundle.spans:
        if span.metadata.get("kind") == "stage":
            row = stages.setdefault(
                (span.run_id, span.stage),
                dict(stage=span.stage, run_id=span.run_id, duration_s=0, tokens=0),
            )
            row["duration_s"] += span.duration_s
    ranked = []
    for call in calls:
        run = call["run_id"]
        span = by_id.get((run, call["span_id"]))
        name = span.stage if span else call["task"].partition(":")[0]
        row = stages.setdefault((run, name), dict(stage=name, run_id=run, duration_s=0, tokens=0))
        tokens = call["tokens"] or call["tokens_in"] + call["tokens_out"]
        row["tokens"] += tokens
        row["call_seconds"] = row.get("call_seconds", 0) + (call["elapsed"] or 0)
        ranked.append(
            dict(
                run_id=run,
                stage=name,
                role=call["role"],
                subject=call["subject"],
                task=call["task"],
                span_id=call["span_id"],
                status=call["status"],
                duration_s=call["elapsed"] or 0,
                tokens=tokens,
            )
        )
    for row in stages.values():
        if not row["duration_s"]:
            row["duration_s"] = row.get("call_seconds", 0)

    def top(items):
        return sorted(items, key=lambda r: (r["duration_s"], r["tokens"]), reverse=True)[:5]

    return top(stages.values()), top(ranked)


def _rework(events):
    paths, previous = [], {}
    for event in events:
        run, stage, kind = event["run_id"], event["stage"], event["kind"]
        meta = event["metadata"]
        repair = kind == "stage" and (
            stage in REWORK or meta.get("rework") or (previous.get(run), stage) in REWORK_EDGES
        )
        file = kind == "file_repair" and event["state"] == "running"
        if repair or file or meta.get("action") in {"retry", "reject"}:
            paths.append(
                dict(
                    run_id=run,
                    from_stage=previous.get(run),
                    to_stage=stage,
                    subject=event["subject"],
                    reason=meta.get("reason") or event["detail"],
                    revision=event["revision"],
                )
            )
        if kind == "stage":
            previous[run] = stage
    return paths


def _human(bundle):
    waits = {}
    for event in bundle.activities:
        if event["state"] == "waiting_input":
            waits.setdefault(event["run_id"], []).append(event["created"])
    humans = [d for d in bundle.decisions if d["actor"] == "human"]
    durations = []
    for decision in sorted(bundle.decisions, key=lambda d: d["answered_at"]):
        queue = waits.get(decision["run_id"], [])
        start = None
        while queue and queue[0] <= decision["answered_at"]:
            start = queue.pop(0)
        if start is not None and decision["actor"] == "human":
            durations.append(decision["answered_at"] - start)
    tasks = sum(e["metadata"].get("actor") == "human" for e in bundle.activities)
    count = len(humans) + tasks
    return count, sum(durations) if len(durations) == count else None


def _causes(bundle, calls):
    """Keep failed attempts as evidence, distinguishing successful retries."""
    successful = {(c["run_id"], c["task"]): i for i, c in enumerate(calls) if c["status"] == "ok"}
    causes = []
    for index, call in enumerate(calls):
        if call["status"] not in {"ok", "pending"}:
            causes.append(
                dict(
                    run_id=call["run_id"],
                    span_id=call["span_id"],
                    stage=call["task"].partition(":")[0],
                    subject=call["subject"],
                    role=call["role"],
                    status=call["status"],
                    recovered=successful.get((call["run_id"], call["task"]), -1) > index,
                    reason=call["diagnostic"] or call["status"],
                )
            )
    for event in bundle.activities:
        if event["state"] in {"failed", "blocked", "interrupted"}:
            causes.append(
                dict(
                    run_id=event["run_id"],
                    span_id=event["span_id"],
                    stage=event["stage"],
                    subject=event["subject"],
                    reason=event["detail"],
                )
            )
    for run in bundle.run_meta.get("runs", [bundle.run_meta]):
        for issue in run.get("blockers", []):
            causes.append(
                dict(
                    run_id=run["id"],
                    stage=run["stage"],
                    reason=issue["description"],
                    code=issue["code"],
                )
            )
        if run["status"] in {"failed", "partial", "interrupted"}:
            causes.append(
                dict(
                    run_id=run["id"],
                    stage=run["stage"],
                    reason=run.get("error") or run.get("stop_reason") or run["status"],
                )
            )
    return causes


def build_postmortem(bundle: WorkflowTraceBundle) -> PostMortemReport:
    calls = [c for c in bundle.model_calls if c["status"] != "cached"]
    inputs = sum(c["tokens_in"] for c in calls)
    cached = sum(c["cached_tokens"] for c in calls)
    stages, attempts = _rank(bundle, calls)
    paths = _rework(bundle.activities)
    count, seconds = _human(bundle)
    runs = bundle.run_meta.get("runs", [bundle.run_meta])
    return PostMortemReport(
        total_duration_s=sum(r.get("duration_s", r["elapsed"]) for r in runs),
        total_calls=len(calls),
        tokens_in=inputs,
        tokens_out=sum(c["tokens_out"] for c in calls),
        total_tokens=sum(c["tokens"] or c["tokens_in"] + c["tokens_out"] for c in calls),
        cached_tokens=cached,
        cache_hit_rate=cached / inputs if inputs else 0,
        top_stages=stages,
        top_calls=attempts,
        rework_count=len(paths),
        rework_paths=paths,
        human_interventions=count,
        human_duration_s=seconds,
        root_causes=_causes(bundle, calls),
    )


def render_postmortem_json(report: PostMortemReport | WorkflowTraceBundle) -> str:
    if isinstance(report, WorkflowTraceBundle):
        report = report.postmortem or build_postmortem(report)
    return report.model_dump_json(indent=2)


def _first_pass_stats(bundle: WorkflowTraceBundle) -> list[tuple[str, int, int]]:
    """统计每个阶段唯一任务的一次性校验通过率（首次尝试即 ok）。"""
    first_status: dict[tuple[str, str], tuple[str, str]] = {}
    for call in bundle.model_calls:
        if call["status"] == "cached":
            continue
        key = (call["run_id"], call["task"])
        if key not in first_status:
            first_status[key] = (call["task"].partition(":")[0], call["status"])
    totals: dict[str, list[int]] = {}
    for stage, status in first_status.values():
        pair = totals.setdefault(stage, [0, 0])
        pair[1] += 1
        if status == "ok":
            pair[0] += 1
    return sorted(((stage, passed, count) for stage, (passed, count) in totals.items()),
                  key=lambda item: (item[1] / item[2], -item[2]))


@protected_export
def render_postmortem_markdown(report: PostMortemReport | WorkflowTraceBundle) -> str:
    source_bundle = report if isinstance(report, WorkflowTraceBundle) else None
    if isinstance(report, WorkflowTraceBundle):
        report = report.postmortem or build_postmortem(report)
    wait = "未知" if report.human_duration_s is None else f"{report.human_duration_s:.2f} 秒"
    lines = [
        "# 工作流复盘",
        "",
        f"运行 {report.total_duration_s:.2f} 秒，调用 {report.total_calls} 次，共 {report.total_tokens} Token。",
        f"输入 {report.tokens_in}，输出 {report.tokens_out}，缓存命中率 {report.cache_hit_rate:.1%}。",
        f"人工干预 {report.human_interventions} 次，等待时间 {wait}。",
    ]
    for title, rows in (
        ("耗时最长的阶段", report.top_stages),
        ("耗时最长的调用", report.top_calls),
    ):
        lines.extend(["", f"## {title}（前 5）"])
        for row in rows:
            label = STAGES.get(row["stage"], row["stage"])
            target = " ".join(filter(None, [row.get("role"), row.get("subject")]))
            lines.append(f"- {label} {target} · {row['duration_s']:.2f} 秒 · {row['tokens']} Token")
    if source_bundle is not None:
        stats = _first_pass_stats(source_bundle)
        if stats:
            lines.extend(["", "## 阶段首通率"])
            for stage, passed, total in stats:
                label = STAGES.get(stage, stage)
                lines.append(f"- {label}：{passed}/{total}（{passed / total:.0%}）")
    lines.extend(["", f"## 返工（{report.rework_count} 次）"])
    for path in report.rework_paths:
        lines.append(
            f"- {path['from_stage'] or '未知'} → {path['to_stage']} {path['subject'] or ''} · {path['reason']}"
        )
    lines.extend(["", "## 失败与阻塞线索"])
    for item in report.root_causes:
        label = "（重试成功）" if item.get("recovered") else ""
        parts = [item["run_id"], item["stage"], item.get("role"), item.get("subject")]
        lines.append(f"- {' / '.join(filter(None, parts))} · {item['reason']}{label}")
    if not report.root_causes:
        lines.append("未记录失败或阻塞。")
    return "\n".join(lines) + "\n"

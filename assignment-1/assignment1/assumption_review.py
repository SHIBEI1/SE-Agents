"""Review product assumptions separately from independently checked factual conditions."""

from assignment1 import decision_policy, funnel, traceability
from assignment1.argumentation import option_ref, record_event
from assignment1.convergence import DeliberationController, assumption_pending, unresolved
from assignment1.options import constraints, next_id
from integration.planning import fingerprint
from integration.schemas import Blackboard, Evidence, RequirementLink, digest


def selected(board):
    return next(x for x in board.options if x.id == board.deliberation.frozen_option)


def facts(board: Blackboard) -> list[dict]:
    f = funnel.state(board)
    if not f or not f.scope_frozen or not board.proposal:
        return []
    option = selected(board)
    pending = set(assumption_pending(board, option))
    optional = (
        decision_policy.noncritical_fact_ids(board, option)
        if board.deliberation.practical_review
        else set()
    )
    issues = [
        x
        for x in unresolved(board, option, major_only=False)
        if x.kind == "factual"
        and x.id not in optional
        and x.option_version == option.version
        and x.status == "awaiting_evidence"
    ]
    pending.update(x.assumption_id for x in issues)
    rows = [
        {
            "ref": a.id,
            "statement": a.statement,
            "hint": a.verification_plan,
            "issues": [x.id for x in issues if x.assumption_id == a.id],
        }
        for a in option.assumptions
        if a.id in pending and a.status != "refuted"
    ]
    rows.extend(
        {"ref": x.id, "statement": x.reason, "hint": x.action, "issues": [x.id]}
        for x in issues
        if not x.assumption_id
    )
    return rows


def draft_items(board: Blackboard) -> list[dict]:
    f = funnel.state(board)
    if not f or not f.scope_frozen or not board.engineering.requirements:
        return []
    spec = board.engineering.requirements
    return [
        {
            "ref": f"SPEC-{i + 1}",
            "index": i,
            "statement": text,
            "hint": "确认它是否符合首版使用方式。修改只更新这一条假设。",
        }
        for i, text in enumerate(spec.assumptions)
        if not text.startswith("讨论中尚未解决的约束、假设或剩余风险")
    ]


def reviewed_texts(board, spec):
    if not spec or not spec.decision_context:
        return {}
    refs = set(spec.decision_context.decision_ids)
    return {
        d.value["ref"]: d.value["statement"]
        for d in board.decisions
        if d.kind == "funnel_assumption"
        and d.id in refs
        and d.value["ref"].startswith("SPEC-")
        and d.value["option_id"] == spec.decision_context.option_id
        and d.value["option_version"] == spec.decision_context.option_version
    }


def payload(board, item, step, total):
    option = selected(board)
    document = board.engineering.requirements
    factual = "index" not in item
    return {
        **item,
        "step": step,
        "total": total,
        "scope": funnel.features(funnel.state(board)),
        "hard_constraints": constraints(board),
        "needs_evidence": factual,
        "option_id": option.id,
        "option_version": option.version,
        "snapshot": digest([option.id, option.version, item]) if factual else fingerprint(document),
    }


def apply(board, item, record):
    option = selected(board)
    f = funnel.state(board)
    data = record.value
    ref = item["ref"]
    text = data.get("statement", item["statement"]).strip()
    data.update(
        original=item["statement"],
        statement=text,
        option_id=option.id,
        option_version=option.version,
    )
    f.decision_refs.append(record.id)
    board.engineering.requirements_approval = None
    if "index" in item:
        spec = board.engineering.requirements
        traceability.verify_baseline_trace(board)
        if spec.assumptions[item["index"]] != item["statement"]:
            raise ValueError("假设内容已更新，请刷新。")
        spec.assumptions[item["index"]] = text
        spec.decision_context.decision_ids.append(record.id)
        funnel.validate_spec(board, spec)
        traceability.save_trace(
            board, spec, traceability.RequirementSources(links=board.deliberation.trace.links)
        )
        return

    if data["action"] == "edit" and not any(a.id == ref for a in option.assumptions):
        # Keep the original challenge intact. Pass the correction to the independent reviewer.
        data["excerpt"] = f"修正后的事实为「{text}」。依据为{data['excerpt']}"[:2400]
    evidence = Evidence(
        id=next_id(board, "EVD", len(board.evidence) + 1),
        source=data["source"],
        excerpt=data["excerpt"],
        judgment="supported",
    )
    board.evidence.append(evidence)
    data["evidence_id"] = evidence.id
    for a in option.assumptions:
        if a.id == ref:
            if a.statement != text:
                data["prior_evidence_ids"] = a.evidence_ids.copy()
                a.evidence_ids.clear()
                a.statement = text
            a.evidence_ids.append(evidence.id)
            # Only an independent review can close an existing factual objection.
            a.status = "unverified" if item["issues"] else "supported"
    for issue in board.objections:
        if issue.id in item["issues"]:
            issue.evidence_id, issue.decision_id = evidence.id, record.id
    record_event(
        board,
        option,
        author=record.actor,
        kind="EVIDENCE",
        relation="derives_from",
        targets=[*item["issues"], option_ref(option)],
        content=evidence.excerpt,
        rationale=record.reason,
        evidence_ids=[evidence.id],
    )
    option.hard_constraint_results.clear()


def restore_draft(board, config):
    """Recheck a saved draft against the original signoffs, without a new generation."""
    option = selected(board)
    verdict = DeliberationController(config).evaluate(board, option, signed=True)
    if verdict.status not in {"CONVERGED", "ADJUDICATED", "CONDITIONAL"}:
        raise ValueError(verdict.reason)
    board.deliberation.convergence = verdict
    spec = board.engineering.requirements
    funnel.validate_spec(board, spec, final=False)
    spec = traceability.retain_uncertainties(board, spec)
    funnel.validate_spec(board, spec)
    decisions = traceability.approved_decisions(board)
    if len(decisions) != 1 or traceability.approved_rulings(board):
        raise ValueError("存在多项来源，需单独核对需求追踪映射。")
    # validate_spec already proved an exact one-to-one frozen feature mapping.
    trace = traceability.RequirementSources(
        links=[
            RequirementLink(
                requirement_id=r.id,
                source_ids=[decisions[0].id],
                rationale=f"已选方案的首版冻结功能「{r.description}」，对应 {r.id}。",
            )
            for r in spec.requirements
        ]
    )
    traceability.save_trace(board, spec, trace)
    board.engineering.requirements = spec
    board.engineering.requirements_approval = None
    board.outcome = board.stop_reason = None

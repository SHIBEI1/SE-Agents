"""Authority, versioned decisions, and review dependencies for assignment one."""
from __future__ import annotations

import time
from typing import Literal

from pydantic import Field

from assignment1.argumentation import SUCCESSFULLY_CLOSED, move_objection, option_ref, record_event
from assignment1.exploration import core_goals
from assignment1.options import constraints, normalized
from integration.schemas import ROLES, Blackboard, Decision, Objection, Option, Record, Text, digest


def enabled(board: Blackboard) -> bool:
    return bool(board.deliberation and board.deliberation.delegated_decisions)


def design_text(option: Option) -> list[str]:
    return [option.title, option.approach, *option.features, option.limitations,
            *option.implementation_path, option.validation_plan or ""]


def review_scope(board: Blackboard) -> dict:
    problem = board.deliberation.problem if board.deliberation else None
    return {
        "user_idea": board.idea,
        "problem": {
            key: [item.model_dump(include={"id", "text", "origin"})
                  for item in getattr(problem, key)]
            for key in ("goals", "non_goals", "hard_constraints", "success_criteria")
        } if problem else {},
    }


def evidence_for(board: Blackboard, option: Option, issue: Objection) -> set[str]:
    refs = {issue.evidence_id} | set(issue.basis_ids)
    refs.update(ref for item in option.assumptions if item.id == issue.assumption_id
                for ref in item.evidence_ids)
    refs.update(ref for row in issue.transitions if row.option_version == option.version
                for ref in row.evidence_ids)
    refs.update(basis_evidence(board, option, issue))
    return refs & {item.id for item in board.evidence}


def basis_evidence(board: Blackboard, option: Option, issue: Objection) -> set[str]:
    return {
        linked.evidence_id for linked in board.objections
        if linked.id in issue.basis_ids and linked.evidence_id
        and linked.option_id == option.id and linked.option_version == option.version
    } | {
        ref for item in option.assumptions if item.id in issue.basis_ids for ref in item.evidence_ids
    }


def triage(board: Blackboard, option: Option, issue: Objection) -> None:
    """Model severity is advisory. Corroboration must be tied to this version."""
    if issue.blocking_level == "P0" and issue.option_version == option.version:
        return
    failed = {check.constraint_id for check in option.hard_constraint_results if check.result == "FAIL"}
    refuted = {item.id for item in option.assumptions if item.critical and item.status == "refuted"}
    linked_refs = set(issue.basis_ids) | {issue.assumption_id}
    issue.blocking_level = (
        "P0" if linked_refs & (failed | refuted)
        else "P1" if issue.severity == "major"
        else "P3" if issue.preference_only and issue.kind in {"value", "tradeoff"}
        else "P2"
    )
    issue.decision_owner = "decision_owner" if issue.blocking_level == "P1" else "agent"
    issue.requires_user_input = False


def classify(issue):
    text = issue.reason + issue.action
    for category, words, owner, sections in (
        ("安全与隐私", ("安全", "隐私", "越权", "泄露"), "tech", ("implementation_path", "limitations")),
        ("数据一致性", ("一致性", "并发", "重复预约", "冲突写入"), "tech", ("data_dependency", "implementation_path")),
        ("验收标准", ("验收", "测试", "判定条件"), "devil", ("validation_plan",)),
        ("用户体验", ("交互", "操作", "界面", "体验"), "user", ("features",)),
    ):
        if any(word in text for word in words):
            break
    else:
        category, owner, sections = {
            "technical": ("技术可行性", "tech", ("implementation_path", "limitations")),
            "factual": ("技术可行性", "tech", ("assumptions",)),
            "resource": ("实现成本", "pm", ("estimated_cost", "implementation_path")),
            "requirement": ("需求完整性", "pm", ("features", "validation_plan")),
        }.get(issue.kind, ("用户业务偏好", "user", ("features", "limitations")))
    return category, owner, ["approach", *sections]


def related(issue, role):
    return (issue.blocking_level == "P0" or issue.kind == "factual"
            or role in {issue.author, issue.assigned_to, issue.reviewer, *issue.contributors})


def duplicate_issue(
    board: Blackboard, issue, option: Option, *, ignore_new_basis: bool = False,
) -> Objection | None:
    def grams(value: str) -> set[str]:
        text = normalized(value)
        return {text[i:i + 3] for i in range(len(text) - 2)}

    for prior in board.objections:
        if (prior.option_id != option.id or prior.option_version != option.version
                or prior.assumption_id != issue.assumption_id or prior.kind != issue.kind
                or prior.severity != issue.severity
                or classify(prior)[0] != classify(issue)[0]
                or (not ignore_new_basis and (
                    set(getattr(issue, "basis_ids", [])) - set(prior.basis_ids)
                    or getattr(issue, "hard_block_quote", None) != prior.hard_block_quote
                ))):
            continue
        # Ignore hedging only when the requested action agrees.
        same_action = normalized(prior.action) == normalized(issue.action)
        if normalized(prior.reason) == normalized(issue.reason):
            return prior
        if same_action and normalized(prior.reason).replace("建议优先", "建议") == normalized(
            issue.reason
        ).replace("建议优先", "建议"):
            return prior
        left, right = grams(prior.reason), grams(issue.reason)
        shared = prior.assumption_id or set(prior.basis_ids).intersection(issue.basis_ids)
        if shared and same_action and min(len(left), len(right)) >= 4 and (
            len(left & right) / len(left | right) >= 0.72
            or (normalized(prior.action) == normalized(issue.action)
                and len(left & right) / min(len(left), len(right)) >= 0.5)
        ):
            return prior
    return None


def adjudicate(
    board: Blackboard, option: Option, selection: Decision, roles=(), *, during_signoff: bool = False,
) -> Decision | None:
    from assignment1.trade_study import role_scores

    if (selection.kind != "select" or selection not in board.decisions
            or selection.value.get("option_id") != option.id
            or (board.deliberation.frozen_option, board.deliberation.frozen_version) != (option.id, option.version)):
        return None
    issues = [item for item in board.objections if item.option_id == option.id
              and item.option_version == option.version and item.blocking_level == "P1"
              and item.decision_owner == "decision_owner" and item.kind != "factual" and not item.hard_block_quote
              and item.status not in SUCCESSFULLY_CLOSED]
    roles = tuple(role for role in ROLES if role in roles)
    if not issues and not roles:
        return None
    issue_ids = [item.id for item in issues]
    role_field = "review_roles" if during_signoff else "score_roles"
    if not issue_ids and roles:
        for entry in current_decisions(board, option):
            if set(roles) <= set(entry.value.get(role_field, [])):
                return entry
    evidence_ids = sorted(set().union(*(evidence_for(board, option, issue) for issue in issues)))
    responses = {}
    for event in board.deliberation.events:
        if (event.option_id == option.id and event.option_version in {option.version, option.version - 1}
                and event.relation == "responds_to"):
            for ref in set(issue_ids).intersection(event.target_ids):
                responses[ref] = event.id
    risks = {item.id: item.reason for item in issues}
    scores = role_scores(board, option)
    relevant = set(roles) | {item.author for item in issues} | {
        role for item in issues for role in item.contributors
    }
    reasons = {
        role: scores[role].rationale for role in ROLES if role in relevant and role in scores
    }
    dissent = {role: board.signoffs[role].reason for role in roles} if during_signoff else {}
    rationale = (
        f"{selection.reason} 保留当前版本的功能和实现边界。"
        "未纳入的设计建议进入后续验证，相关异议及不同立场保留在记录中。"
    )[:2400]
    dispositions = {}
    for item in issues:
        refs = sorted(evidence_for(board, option, item))
        basis = [f"{selection.id} {option_ref(option)}", *refs]
        response = next((e for e in board.deliberation.events if e.id == responses.get(item.id)), None)
        if response:
            basis.append(f"{response.id} {response.rationale[:400]}")
        boundary = {
            "resource": option.estimated_cost or option.limitations,
            "requirement": "、".join(option.features),
            "value": option.value,
            "tradeoff": option.limitations,
        }.get(item.kind, option.approach)
        dispositions[item.id] = (
            f"依据{'、'.join(basis)[:650]}，保留已选{item.category or item.kind}边界「{boundary[:350]}」。"
            f"取舍依据：{reasons.get(item.author, selection.reason)[:400]}。"
            f"保留风险「{item.reason[:400]}」，验证时复查「{item.action[:400]}」。"
        )
    if dispositions:
        rationale = " ".join(f"{key} {text}" for key, text in dispositions.items())[:2400]
    decision = Decision(
        id=f"DEC-{len(board.decisions) + 1:03}", kind="adjudicate",
        reason=rationale, actor="orchestrator", answered_at=time.time(),
        value={
            "option_id": option.id, "option_version": option.version, "selection_id": selection.id,
            "issue_ids": issue_ids, "review_roles": list(roles) if during_signoff else [],
            "score_roles": [] if during_signoff else list(roles),
            "disposition": "retain_selected_design", "evidence_ids": evidence_ids,
            "issue_rationales": dispositions, "responses": responses, "accepted_risks": {**risks, **dissent},
            "rejected_alternatives": {item.id: item.action for item in issues},
            "affected_roles": [role for role in ROLES if role in relevant],
            "score_rationales": reasons, "guardrails": constraints(board),
            "estimated_cost": option.estimated_cost,
        },
    )
    board.decisions.append(decision)
    for issue in issues:
        move_objection(board, issue, option, "adjudicated", "program", dispositions[issue.id])
        issue.decision_id = decision.id
    record_event(
        board, option, author="program", kind="ACCEPT", relation="resolves",
        targets=[option_ref(option), decision.id, *issue_ids], content="采用当前候选的设计取舍。",
        rationale=rationale, evidence_ids=evidence_ids,
    )
    return decision


def current_decisions(board: Blackboard, option: Option) -> list[Decision]:
    return [item for item in board.decisions if item.kind == "adjudicate"
            and item.value.get("option_id") == option.id
            and item.value.get("option_version") == option.version
            and all(any(issue.id == ref and issue.status == "adjudicated"
                        and issue.decision_id == item.id for issue in board.objections)
                    for ref in item.value["issue_ids"])]


def archive_reviews(board: Blackboard) -> None:
    ledger = board.deliberation
    if ledger and ledger.delegated_decisions and board.proposal:
        snapshot = digest(board.proposal.model_dump())
        if snapshot == board.review_snapshot_hash:
            ledger.prior_signoffs = {role: item.model_copy(deep=True) for role, item in board.signoffs.items()
                                     if role in ledger.review_bindings
                                     and ledger.review_bindings[role].snapshot == snapshot}
            ledger.review_source = {role: ledger.review_bindings[role] for role in ledger.prior_signoffs}
        ledger.review_bindings.clear()
    board.signoffs.clear()
    board.review_snapshot_hash = None


def review_sections(board: Blackboard, role) -> dict[str, str]:
    excluded = {"背景与问题", "决策依据", "未决问题与分歧", "讨论中的取舍", "关键设计取舍",
                "已接受风险与保留意见"}
    if role in {"tech", "user"} and not constraints(board):
        excluded.add("里程碑")
    if role == "user":
        excluded.add("商业模式或资源方式")
    return {key: value for key, value in board.proposal.sections.items() if key not in excluded}


def review_dependencies(board: Blackboard, option: Option, role) -> str:
    relevant = [o for o in board.objections if o.option_id == option.id
                and o.option_version == option.version and related(o, role)]
    issues = [o.model_dump(exclude={"transitions", "reports", "option_version", "target_ids",
                                    "created_round", "resolved_round", "revision_count"}) for o in relevant]
    evidence_ids = {ref for a in option.assumptions for ref in a.evidence_ids}
    evidence_ids.update(ref for check in option.hard_constraint_results for ref in check.evidence_ids)
    for issue in relevant:
        evidence_ids.update(evidence_for(board, option, issue))
    funnel = board.deliberation.funnel_state
    return digest({
        "generation": board.deliberation.generation,
        "problem": review_scope(board),
        "scope": [funnel.required_features, funnel.deferred_features, funnel.excluded_features,
                  funnel.scope_frozen, funnel.user_preferences] if funnel else None,
        "validation": board.deliberation.post_build_validation_ids,
        "frame": board.frame.model_dump() if board.frame else None,
        "candidate": option.model_dump(exclude={
            "status", "claim_ids", "parent_option_ids", "parent_versions", "change_reason",
            "version", "exploration_choices", "benefits",
            *({"estimated_cost"} if role == "user" else set()),
        }),
        "document": review_sections(board, role), "issues": issues,
        "evidence": [e.model_dump() for e in board.evidence if e.id in evidence_ids],
        "decisions": [entry.model_dump() for entry in current_decisions(board, option)
                      if entry.value["issue_ids"] and role in entry.value["affected_roles"]],
    })


class HardFinding(Record):
    issue_id: str
    verdict: Literal["confirmed", "refuted", "uncertain"]
    rationale: Text
    failure: Literal["current_defect", "missing_validation"] = "current_defect"
    failure_class: Literal[
        "core_logic", "security", "data_integrity", "environment", "scope_expansion", "implementation_detail",
    ] = "core_logic"


class HardReview(Record):
    findings: list[HardFinding] = Field(min_length=1, max_length=16)


def noncritical_fact_ids(board: Blackboard, option: Option) -> set[str]:
    assumptions = {item.id for item in option.assumptions if not item.critical and item.status != "refuted"}
    if board.deliberation.practical_review:
        assumptions.update(board.deliberation.post_build_validation_ids)
    related = [item for item in board.objections if item.option_id == option.id
               and item.option_version == option.version]
    known = assumptions | {
        item.id for item in related if item.kind == "factual"
        and item.assumption_id in assumptions and not evidence_for(board, option, item)
    }
    # Rewording an unverified fact as a technical objection must not manufacture
    # independent evidence. Follow only chains grounded in the noncritical facts.
    while True:
        additions = set()
        for item in related:
            refs = (set(item.basis_ids) | ({item.assumption_id} if item.assumption_id else set())) - {item.id}
            if refs and refs <= known and not evidence_for(board, option, item):
                additions.add(item.id)
        if additions <= known:
            return known
        known.update(additions)


def optional_claim(board: Blackboard, option: Option, issue: Objection) -> bool:
    refs = (set(issue.basis_ids) | ({issue.assumption_id} if issue.assumption_id else set())) - {issue.id}
    return bool(issue.option_id == option.id and issue.option_version == option.version
                and issue.hard_block_quote and issue.status not in SUCCESSFULLY_CLOSED
                and refs and refs <= noncritical_fact_ids(board, option)
                and not evidence_for(board, option, issue))


def defer_optional_claims(board: Blackboard, option: Option) -> bool:
    changed = False
    for issue in board.objections:
        if not optional_claim(board, option, issue):
            continue
        issue.hard_block_quote = None
        issue.blocking_level = "P2"
        issue.decision_owner = "agent"
        if issue.kind != "factual":
            move_objection(board, issue, option, "deferred", "program",
                           "依据仅为当前版本的非关键待验证假设，保留验收记录，不构成已证实的设计缺陷。")
        changed = True
    return changed


def review_hard_claims(board: Blackboard, option: Option, model) -> None:
    if board.deliberation.practical_review:
        defer_optional_claims(board, option)
    issues = [item for item in board.objections if item.option_id == option.id
              and item.option_version == option.version and item.hard_block_quote
              and item.status not in SUCCESSFULLY_CLOSED
              and (item.blocking_level != "P0" or item.kind == "factual" or board.deliberation.practical_review)]
    groups = {role: [] for role in ROLES}
    signatures = {}
    for issue in issues:
        evidence = evidence_for(board, option, issue)
        if issue.blocking_level == "P0" and issue.kind != "factual" and not board.deliberation.practical_review:
            continue
        if issue.kind == "factual" and not evidence:
            issue.hard_block_quote = None
            issue.blocking_level = "P1"
            issue.decision_owner = "agent"
            continue
        signature = digest({
            "review_policy_version": 2 if board.deliberation.practical_review else 0,
            "candidate": option.model_dump(include={
                "id", "version", "title", "approach", "features", "limitations", "implementation_path",
                "assumptions", "validation_plan",
            }),
            "issue": issue.model_dump(include={
                "reason", "action", "basis_ids", "hard_block_quote", "kind", "assumption_id",
            }),
            "evidence": [e.model_dump() for e in board.evidence if e.id in evidence],
            "constraints": constraints(board),
            "goals": [item.model_dump() for item in core_goals(board)],
            "scope": review_scope(board),
        })
        if board.deliberation.hard_claim_reviews.get(issue.id) == signature:
            continue
        signatures[issue.id] = signature
        reporters = {issue.author, *issue.contributors}
        reviewer = next((role for role in ("devil", "tech", "user", "pm") if role not in reporters), None)
        if reviewer:
            groups[reviewer].append(issue)
    for reviewer, batch in groups.items():
        for offset in range(0, len(batch), 12):
            group = batch[offset:offset + 12]
            by_id = {item.id: item for item in group}

            def validate(reply: HardReview) -> None:
                ids = [item.issue_id for item in reply.findings]
                if len(ids) != len(by_id) or set(ids) != by_id.keys():
                    raise ValueError("硬性缺陷复核须逐条引用本批异议。")

            relevant = set().union(*(evidence_for(board, option, issue) for issue in group))
            goals = core_goals(board)
            grounding_refs = constraints(board).keys() | relevant | {item.id for item in goals}
            answer = model.run(
                "hard_block_review", reviewer,
                {"option": option.model_dump(), "constraints": constraints(board),
                 "scope": review_scope(board),
                 "goals": [item.model_dump() for item in goals],
                 "issues": [item.model_dump(exclude={"transitions"}) for item in group],
                 "evidence": [e.model_dump() for e in board.evidence if e.id in relevant]},
                HardReview, validate,
            )
            for finding in answer.findings:
                issue = by_id[finding.issue_id]
                grounded = (
                    len(issue.hard_block_quote) >= 4
                    and any(issue.hard_block_quote in value for value in design_text(option))
                ) or bool(set(issue.basis_ids) & grounding_refs)
                delivery_validation = board.deliberation.practical_review and finding.failure_class in {
                    "environment", "scope_expansion", "implementation_detail",
                } and not evidence_for(board, option, issue)
                if delivery_validation:
                    refs = set(issue.basis_ids) | ({issue.assumption_id} if issue.assumption_id else set())
                    # Preserve uncertainty and its provenance; this is a delivery task,
                    # not fabricated evidence that the environment has passed.
                    for assumption in option.assumptions:
                        linked = {item.id for item in board.objections
                                  if item.assumption_id == assumption.id and item.option_id == option.id}
                        if assumption.status != "refuted" and (assumption.id in refs or refs & linked):
                            board.deliberation.post_build_validation_ids.append(assumption.id)
                    board.deliberation.post_build_validation_ids.extend([issue.id, *refs & {
                        item.id for item in board.objections if item.option_id == option.id and item.kind == "factual"
                    }])
                    board.deliberation.post_build_validation_ids = list(dict.fromkeys(
                        board.deliberation.post_build_validation_ids,
                    ))
                if (finding.failure == "missing_validation" or delivery_validation
                        or (board.deliberation.practical_review and finding.verdict == "uncertain")):
                    issue.hard_block_quote = None
                    issue.blocking_level = "P1" if issue.kind == "factual" else "P2"
                    issue.decision_owner = "agent"
                    if issue.kind != "factual":
                        move_objection(board, issue, option, "deferred", "program", finding.rationale)
                elif finding.verdict == "confirmed" and grounded:
                    issue.blocking_level = "P0"
                    issue.decision_owner = "agent"
                elif finding.verdict == "refuted" and (
                    grounded or bool(evidence_for(board, option, issue))
                ):
                    issue.hard_block_quote = None
                    issue.blocking_level = "P2"
                    issue.decision_owner = "agent"
                    if issue.kind != "factual":
                        move_objection(
                            board, issue, option, "deferred", "program", finding.rationale,
                            evidence_ids=tuple(sorted(evidence_for(board, option, issue))),
                        )
                record_event(
                    board, option, author=reviewer, kind="ACCEPT" if finding.verdict == "refuted" else "CHALLENGE",
                    relation="resolves" if finding.verdict == "refuted" else "attacks",
                    targets=[issue.id, option_ref(option)], content=finding.verdict, rationale=finding.rationale,
                )
                board.deliberation.hard_claim_reviews[issue.id] = signatures[issue.id]

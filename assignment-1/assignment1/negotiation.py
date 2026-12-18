from __future__ import annotations

from collections import defaultdict
from typing import Literal

from pydantic import Field

from assignment1 import decision_policy
from assignment1.argumentation import contributors, move_objection, option_ref, record_event
from assignment1.options import core, inherit_assumptions, next_id
from integration.schemas import (
    Blackboard,
    Claim,
    Decision,
    Objection,
    Option,
    OptionSeed,
    Record,
    Role,
    Text,
)

MAX_ISSUES_PER_OPTION = 6
REVIEWABLE_KINDS = {"technical", "tradeoff", "resource"}


class Response(Record):
    issue_id: str
    action: Literal["accept", "counter", "request_evidence", "revise"]
    content: Text
    rationale: Text


class Responses(Record):
    responses: list[Response]
    revision: OptionSeed | None = None


class RevisionPatch(Record):
    approach: Text | None = None
    features: list[Text] | None = Field(default=None, min_length=1, max_length=8)
    limitations: Text | None = None
    implementation_path: list[Text] | None = Field(default=None, min_length=1, max_length=6)
    data_dependency: Text | None = None
    estimated_cost: Text | None = None
    validation_plan: Text | None = None


class RevisionDesign(Record):
    patch: RevisionPatch | None = None
    option: OptionSeed | None = None
    rationale: Text


def patched_option(old: Option, patch: dict) -> OptionSeed:
    original = old.model_dump(include=set(OptionSeed.model_fields))
    original["assumptions"] = [a.model_dump(include={"statement", "critical", "verification_plan"})
                               for a in old.assumptions]
    return OptionSeed.model_validate(original | patch)


def materialize(old: Option, reply: RevisionDesign, editable: list[str]) -> OptionSeed | None:
    if reply.patch is None:
        return reply.option
    patch = reply.patch.model_dump(exclude_none=True)
    if reply.option or not patch or not patch.keys() <= set(editable):
        raise ValueError("局部修订只能指定 editable_fields 中的字段，不能同时提交完整方案。")
    updated = patched_option(old, patch)
    if updated == patched_option(old, {}):
        raise ValueError("补丁没有实质性变化。")
    return updated


class Finding(Record):
    issue_id: str
    verdict: Literal["resolved", "rejected", "retained"]
    rationale: Text
    evidence_ids: list[str] = Field(default_factory=list)
    revision_quote: Text | None = None


class RevisionReview(Record):
    findings: list[Finding]


def author(board: Blackboard, option: Option) -> Role:
    claims = {item.id: item for item in board.claims}
    return claims[option.claim_ids[0]].author


def reviewer(board: Blackboard, option: Option, issue: Objection) -> Role | None:
    available = {"devil", "tech", "user"} if issue.severity == "major" else {"devil", "tech", "user", "pm"}
    available -= contributors(board, option)
    if issue.assigned_to:
        available.discard(issue.assigned_to)
    if issue.author in available:
        return issue.author
    return next((role for role in ("devil", "tech", "user", "pm") if role in available), None)


def current_rulings(board: Blackboard, option: Option) -> dict[str, Decision]:
    return {
        item.value["issue_id"]: item for item in board.decisions
        if item.kind == "resolve" and item.actor in {"human", "demo"}
        and item.value.get("issue_id") and item.value.get("option_id") == option.id
        and item.value.get("option_version") == option.version and item.value.get("choice")
    }


def related_evidence(board: Blackboard, option: Option, issue: Objection) -> set[str]:
    refs = {ref for a in option.assumptions if a.id == issue.assumption_id for ref in a.evidence_ids}
    if issue.evidence_id and (option.version == 1 or any(
        event.type == "EVIDENCE" and event.option_id == option.id and event.option_version == option.version
        and issue.id in event.target_ids and issue.evidence_id in event.evidence_ids
        for event in board.deliberation.events
    )):
        refs.add(issue.evidence_id)
    if decision_policy.enabled(board) and issue.basis_ids:
        refs.update(decision_policy.basis_evidence(board, option, issue))
    return refs


def pending(
    board: Blackboard, *, include_minor: bool = False, only: set[str] | None = None,
) -> dict[str, list[Objection]]:
    by_option = defaultdict(list)
    active = {item.id for item in board.options if item.status not in {"rejected", "merged", "superseded"}}
    scope = only if only is not None else set(board.shortlist)
    if scope or only is not None:
        active &= scope
    minor = None
    for issue in board.objections:
        if issue.option_id not in active:
            continue
        if decision_policy.enabled(board) and issue.revision_count >= board.deliberation.issue_limit:
            continue
        if issue.status not in {"open", "retained"}:
            continue
        if decision_policy.enabled(board) and issue.kind != "factual" and issue.blocking_level in {"P0", "P1"}:
            if (issue.blocking_level == "P1" and not issue.hard_block_quote and issue.status == "retained"
                    and any(row.option_version == issue.option_version and row.to_status == "retained"
                            for row in issue.transitions)):
                continue
            by_option[issue.option_id].append(issue)
        elif not decision_policy.enabled(board) and issue.severity == "major" and issue.kind in REVIEWABLE_KINDS:
            by_option[issue.option_id].append(issue)
        elif not decision_policy.enabled(board) and include_minor and minor is None and (
            issue.severity == "minor" and issue.kind in {"tradeoff", "value"} and issue.status == "open"
        ):
            minor = issue
    if minor is not None:
        by_option[minor.option_id].append(minor)
    return {
        ref: sorted(issues, key=lambda item: (item.severity != "major", item.status != "open", item.id))[
            :MAX_ISSUES_PER_OPTION
        ]
        for ref, issues in by_option.items()
    }


def route_new_objections(board: Blackboard) -> None:
    options = {item.id: item for item in board.options}
    for issue in board.objections:
        if issue.status != "open":
            continue
        option = options[issue.option_id]
        if decision_policy.enabled(board):
            issue.category, issue.assigned_to, issue.affected_sections = decision_policy.classify(issue)
            issue.reviewer = reviewer(board, option, issue)
            decision_policy.triage(board, option, issue)
            if issue.blocking_level in {"P2", "P3"} and issue.kind != "factual":
                move_objection(board, issue, option, "deferred", "program", "登记于后续优化事项。")
                continue
        if issue.kind == "factual":
            move_objection(
                board, issue, options[issue.option_id], "awaiting_evidence", "program",
                "需要登记可核查的事实证据。",
            )
        if not decision_policy.enabled(board) and issue.severity == "major" and issue.kind in {"value", "requirement"}:
            move_objection(
                board, issue, options[issue.option_id], "escalated", "program",
                "该取舍影响用户目标或需求，需要人工裁决。",
            )


def context(board: Blackboard, option: Option, issues: list[Objection], *, independent_review: bool = False) -> dict:
    refs = {issue.id for issue in issues}
    evidence_ids = set().union(*(related_evidence(board, option, issue) for issue in issues))
    rulings = current_rulings(board, option)
    events = [
        event for event in board.deliberation.events
        if event.option_id == option.id and refs.intersection(event.target_ids)
        and (not independent_review or event.option_version == option.version or event.relation == "responds_to")
    ]
    if board.deliberation.problem:
        fields = {"author", "option_version", "relation", "target_ids", "content", "rationale", "evidence_ids"}
        covered = set()
        history = []
        for event in reversed(events):
            # The issue record already includes the original challenge.
            if event.relation == "attacks" and event.type == "CHALLENGE":
                continue
            bindings = {(ref, event.relation) for ref in refs.intersection(event.target_ids)}
            if bindings - covered:
                history.append(event.model_dump(include=fields))
                covered.update(bindings)
        history.reverse()
        candidate = option.model_dump(exclude={
            "claim_ids", "parent_option_ids", "parent_versions", "change_reason", "merged_into",
        })
        if independent_review:
            for field in ("value", "benefits", "exploration_choices", "addressed_problem_ids", "elimination_reason"):
                candidate.pop(field)
            referenced = {issue.assumption_id for issue in issues}
            for item in candidate["assumptions"]:
                if item["id"] not in referenced:
                    item.pop("verification_plan")
                    item.pop("option_id")
    else:
        history = [event.model_dump() for event in events[-12:]]
        candidate = option.model_dump()
    local = decision_policy.enabled(board) and all(i.affected_sections for i in issues)
    sections = sorted({field for issue in issues for field in issue.affected_sections})
    if local:
        candidate = {k: v for k, v in candidate.items()
                     if k in {"id", "title", "version", "features", "limitations", "assumptions", "value",
                              "addressed_problem_ids", "exploration_choices", *sections}}
    return {
        **({"editable_fields": sections} if local else {}),
        "goal": board.frame.goal,
        "constraints": board.frame.constraints,
        "scope": decision_policy.review_scope(board),
        "option": candidate,
        "issues": [{**item.model_dump(exclude={"transitions", "reports"}),
                    "decision_id": rulings[item.id].id if item.id in rulings else None} for item in issues],
        **({"required_issue_ids": [item.id for item in issues]} if independent_review else {}),
        **({"allowed_evidence_ids": {
            item.id: sorted(related_evidence(board, option, item) & evidence_ids) for item in issues
        }} if independent_review else {}),
        **({"rulings": [ruling.model_dump() for ref, ruling in rulings.items() if ref in refs]}
           if rulings else {}),
        "evidence": [e.model_dump() for e in board.evidence if e.id in evidence_ids],
        "history": history,
        "round": board.deliberation.negotiation_round,
    }


def validate_response(option: Option, issues: list[Objection], result: Responses) -> None:
    ids = [item.issue_id for item in result.responses]
    if len(ids) != len(issues) or set(ids) != {item.id for item in issues}:
        raise ValueError("提案者必须逐条回应本批实际异议。")
    needs_revision = any(item.action == "revise" for item in result.responses)
    if not needs_revision and result.revision is not None:
        raise ValueError("只有提出 revise 回应时可以附带候选修订。")
    if result.revision and core(result.revision) == core(option):
        raise ValueError("修订必须改变核心机制或功能，仅修改措辞无效。")


def grounded_responses(option: Option, issues: list[Objection], result: Responses) -> Responses:
    known = {item.id for item in issues}
    indexed = {}
    for response in result.responses:
        if response.issue_id in known:
            indexed.setdefault(response.issue_id, response)
    if not indexed:
        raise ValueError("回应未引用本轮提出的任何实际异议。")
    revision = result.revision if any(row.action == "revise" for row in indexed.values()) else None
    grounded = Responses(responses=list(indexed.values()), revision=revision)
    validate_response(option, [issue for issue in issues if issue.id in indexed], grounded)
    return grounded


def record_responses(
    board: Blackboard, option: Option, issues: list[Objection], result: Responses,
) -> None:
    validate_response(option, issues, result)
    options = {item.id: item for item in issues}
    role = issues[0].assigned_to or author(board, option)
    for item in result.responses:
        issue = options[item.issue_id]
        record_event(
            board, option, author=role,
            kind="COUNTER" if item.action == "counter" else "RESPOND", relation="responds_to",
            targets=[issue.id, option_ref(option)], content=item.content, rationale=item.rationale,
        )
        move_objection(board, issue, option, "proposed", role, item.rationale)
        status = "awaiting_evidence" if item.action == "request_evidence" else "awaiting_review"
        move_objection(board, issue, option, status, "program", item.content)
    if result.revision:
        board.deliberation.pending_revisions[option.id] = result.revision
    requests = [item.issue_id for item in result.responses if item.action == "revise"]
    if requests:
        board.deliberation.pending_revision_requests.setdefault(option.id, []).extend(requests)


def revise_options(board: Blackboard) -> None:
    ledger = board.deliberation
    for old in list(board.options):
        seed = ledger.pending_revisions.get(old.id)
        if seed is None:
            continue
        addressed_ids = ledger.pending_revision_requests.get(old.id, [])
        responses = [
            event for event in ledger.events if event.option_id == old.id
            and event.option_version == old.version and event.round_id == ledger.negotiation_round
            and event.relation == "responds_to"
            and set(addressed_ids).intersection(event.target_ids)
        ]
        changes = "；".join(dict.fromkeys(event.content for event in responses))[:2400]
        if decision_policy.enabled(board) and addressed_ids:
            issues = [i for i in board.objections if i.id in addressed_ids]
            if issues and all(i.affected_sections for i in issues):
                allowed = {k for i in issues for k in i.affected_sections}
                if ledger.funnel_state and ledger.funnel_state.scope_frozen:
                    allowed.discard("features")
                patch = seed.model_dump(include=allowed, exclude_unset=True)
                seed = patched_option(old, patch)
                if seed == patched_option(old, {}):
                    continue
                if any(prev.id == old.id and (
                    core(prev) == core(seed) != core(old) or patched_option(prev, {}) == seed
                ) for prev in ledger.option_history):
                    continue
                try:
                    from assignment1 import exploration, funnel

                    exploration.validate_option(board, seed)
                    if ledger.funnel_state:
                        surfaces = [*decision_policy.design_text(seed), seed.data_dependency or "",
                                    seed.estimated_cost or ""]
                        funnel.validate_text(board, [("修订", text) for text in surfaces])
                except ValueError:
                    continue  # Keep the objection pending independent review.
        apply_revision(board, old, seed, changes or "依据已登记的修订请求更新设计。",
                       [*addressed_ids, *(item.id for item in responses)])
    ledger.pending_revisions.clear()
    ledger.pending_revision_requests.clear()
    route_new_objections(board)


def apply_revision(
    board: Blackboard, old: Option, seed: OptionSeed, changes: str, sources: list[str],
) -> None:
    ledger = board.deliberation
    if f := ledger.funnel_state:
        if old.id not in f.active_candidates or old.id in f.eliminated_candidates or old not in board.options:
            raise ValueError("不能修订已淘汰方向或旧版本")
        # Preserve identity and user-facing positioning even when agents rewrite the proposal.
        seed = seed.model_copy(update={
            k: getattr(old, k) for k in ("title", "audience", "scenario", "value", "exploration_choices")
        })
        if f.scope_frozen:
            seed = seed.model_copy(update={"features": old.features})
        ledger.automatic_revisions[old.id] = ledger.automatic_revisions.get(old.id, 0) + 1
    version = old.version + 1
    if ledger.funnel_state and ledger.frozen_option == old.id:
        ledger.frozen_version = version
    ledger.option_history.append(old.model_copy(update={
        "status": "superseded", "elimination_reason": f"由 {old.id}@v{version} 替换",
    }, deep=True))
    payload = old.model_dump(include=set(OptionSeed.model_fields) - {"assumptions"})
    payload.update(seed.model_dump(exclude_unset=True, exclude={"assumptions"}))
    new = Option(
        **payload, id=old.id, version=version,
        claim_ids=old.claim_ids.copy(), parent_option_ids=[old.id],
        parent_versions={old.id: old.version}, change_reason=changes,
        assumptions=inherit_assumptions(old.id, version, seed.assumptions, old.assumptions),
        inherited_limitations=old.inherited_limitations.copy(),
    )
    board.options[board.options.index(old)] = new
    affected = [row for row in ledger.semantic_relations if old.id in (row.left_id, row.right_id)]
    ledger.semantic_history.extend(affected)
    for row in affected:
        ledger.semantic_relations.remove(row)
    claim = Claim(
        id=next_id(board, "CLM", len(board.claims) + 1), author=author(board, old),
        option_id=new.id, option_version=version, rationale=changes,
    )
    board.claims.append(claim)
    new.claim_ids.insert(0, claim.id)
    record_event(
        board, new, author=claim.author, kind="REVISE", relation="revises",
        targets=[option_ref(old), claim.id, *sources], content=new.approach, rationale=changes,
    )
    retained_assumptions = {item.id for item in new.assumptions}
    removed_issues = [
        issue for issue in board.objections if issue.option_id == new.id
        and issue.assumption_id and issue.assumption_id not in retained_assumptions
        and issue.blocking_level != "P0"
    ]
    ledger.objection_history.extend(removed_issues)
    for issue in removed_issues:
        board.objections.remove(issue)
    for issue in board.objections:
        if issue.option_id != new.id:
            continue
        if issue.id in sources:
            issue.revision_count += 1
        if decision_policy.enabled(board) and issue.affected_sections and issue.status in {
            "resolved", "rejected", "deferred", "waived", "adjudicated"
        }:
            changed = [k for k in issue.affected_sections if getattr(old, k) != getattr(new, k)]
            if not changed:
                issue.option_version = version
                continue
            issue.decision_id = None
            move_objection(board, issue, new, "awaiting_review", "program",
                           f"v{old.version} → v{version} 变更 {','.join(changed)}，请原席复核。",
                           reconsidering=True)
            continue
        if ledger.funnel_state and issue.status in {"resolved", "deferred", "adjudicated"} and not (
            set(issue.target_ids) & set(sources) or issue.id in sources or issue.hard_block_quote
        ):
            issue.option_version = version
            continue
        issue.decision_id = None
        if issue.status in {"awaiting_review", "awaiting_evidence", "escalated", "open"}:
            issue.option_version = version
        else:
            move_objection(
                board, issue, new, "awaiting_review", "program",
                "方案已进入新版本，原裁决需要复核。", reconsidering=True,
            )
    reviewed_assumptions = {item.assumption_id for item in board.objections}
    for assumption in new.assumptions:
        if not assumption.critical or assumption.id in reviewed_assumptions:
            continue
        issue = Objection(
            id=next_id(board, "OBJ", len(board.objections) + len(ledger.objection_history) + 1),
            author="program", option_id=new.id, option_version=version, assumption_id=assumption.id,
            kind="factual", severity="major", reason=assumption.statement,
            action=assumption.verification_plan, target_ids=[option_ref(new), assumption.id],
        )
        board.objections.append(issue)
        record_event(
            board, new, author="program", kind="CHALLENGE", relation="attacks",
            targets=[issue.id, *issue.target_ids], content=issue.reason, rationale=issue.action,
        )
    for role, scorecard in list(board.scores.items()):
        remaining = [item for item in scorecard.assessments if item.option_id != new.id]
        if remaining:
            board.scores[role] = scorecard.model_copy(update={"assessments": remaining})
        else:
            del board.scores[role]
    for decision in ledger.design_decisions:
        if decision.selected_option == new.id and decision.option_version == old.version:
            decision.status = "superseded"
    if board.proposal and board.proposal.option_id == new.id:
        decision_policy.archive_reviews(board)
        board.proposal = None


def validate_review(board: Blackboard, issues: list[Objection], result: RevisionReview) -> None:
    known = {item.id: item for item in issues}
    ids = [item.issue_id for item in result.findings]
    if len(ids) != len(known) or set(ids) != known.keys():
        raise ValueError(f"复核必须逐条引用给定异议：{'、'.join(known)}。")
    evidence = {item.id: item for item in board.evidence}
    for item in result.findings:
        issue = known[item.issue_id]
        option = next(o for o in board.options if o.id == issue.option_id)
        if issue.option_version != option.version or issue.status != "awaiting_review":
            raise ValueError("复核只能处理当前候选版本中待复核的异议。")
        relevant = related_evidence(board, option, issue)
        if not set(item.evidence_ids) <= (evidence.keys() & relevant):
            allowed = "、".join(sorted(evidence.keys() & relevant)) or "无"
            raise ValueError(f"{issue.id} 的复核只能引用这些证据编号：{allowed}。")


def grounded_revision(board: Blackboard, option: Option, issue: Objection, quote: str | None) -> bool:
    if not quote or len(quote) < 4 or not any(
        event.type == "REVISE" and event.option_id == option.id and event.option_version == option.version
        and issue.id in event.target_ids for event in board.deliberation.events
    ):
        return False
    prior = next((item for item in reversed(board.deliberation.option_history)
                  if item.id == option.id and item.version == option.version - 1), None)
    if prior is None:
        return False

    def contains(item: Option) -> bool:
        return any(quote in text for text in
                   (item.approach, *item.features, item.limitations, *item.implementation_path,
                    item.validation_plan or "", item.data_dependency or "", item.estimated_cost or ""))

    return contains(option) and not contains(prior)


def update_objections(
    board: Blackboard, option: Option, issues: list[Objection], role: Role, result: RevisionReview,
) -> None:
    validate_review(board, issues, result)
    known = {item.id: item for item in issues}
    if any(issue.option_id != option.id or issue.option_version != option.version
           or reviewer(board, option, issue) != role for issue in issues):
        raise ValueError("只接受当前版本的原异议方或指定独立角色复核。")
    supported = {e.id for e in board.evidence if e.judgment == "supported"}
    for item in result.findings:
        issue = known[item.issue_id]
        action = item.verdict
        rationale = item.rationale
        if issue.kind == "factual":
            assumption = next((a for a in option.assumptions if a.id == issue.assumption_id), None)
            relevant = related_evidence(board, option, issue)
            if not item.evidence_ids or not set(item.evidence_ids) <= (relevant & supported):
                action, rationale = "awaiting_evidence", "缺少与当前假设对应的支持性证据。"
            elif assumption and action in {"resolved", "rejected"}:
                assumption.status = "supported"
        if (not decision_policy.enabled(board)
                and issue.kind in {"value", "requirement"} and issue.severity == "major"):
            action, rationale = "escalated", "新版本仍需由用户裁决此取舍。"
        if action in {"resolved", "rejected"} and issue.severity == "major" and (
            issue.kind in REVIEWABLE_KINDS or issue.blocking_level == "P0"
            or (decision_policy.enabled(board) and issue.kind != "factual")
        ):
            if not (set(item.evidence_ids) & supported or grounded_revision(board, option, issue, item.revision_quote)):
                action, rationale = "retained", "缺少与此异议直接关联的新版改动或支持性证据。"
        move_objection(
            board, issue, option, action, role, rationale, reviewer=role,
            evidence_ids=tuple(item.evidence_ids),
        )
        closed = action in {"resolved", "rejected"}
        record_event(
            board, option, author=role, kind="ACCEPT" if closed else "REJECT",
            relation="resolves" if closed else "attacks", targets=[issue.id, option_ref(option)],
            content=action, rationale=rationale, evidence_ids=list(item.evidence_ids),
        )

from __future__ import annotations

from collections import defaultdict
from statistics import mean

from pydantic import Field

from assignment1 import decision_policy
from assignment1.deliberation import blocking_ids, consensus, shortlisted, validate_score
from assignment1.exploration import missing_core_goals
from assignment1.options import constraints
from integration.schemas import (
    DIMENSIONS,
    ROLES,
    Assessment,
    Blackboard,
    Option,
    Record,
    Role,
    RunConfig,
    Scorecard,
    ScoreChange,
    ScoreDimensionSummary,
    ScoreSummary,
    Text,
)


class Reassessment(Record):
    assessment: Assessment
    reason: Text
    basis_quote: Text | None = None
    evidence_ids: list[str] = Field(default_factory=list, max_length=8)


class ReassessmentBatch(Record):
    options: list[Reassessment] = Field(min_length=1, max_length=3)


def role_scores(board: Blackboard, option: Option) -> dict[Role, Assessment]:
    return {
        role: item for role, card in board.scores.items() for item in card.assessments
        if item.option_id == option.id and item.option_version == option.version
    }


def summarize(board: Blackboard, option: Option, config: RunConfig) -> ScoreSummary:
    by_role = role_scores(board, option)
    dimensions = {}
    disagreements = {}
    for key in DIMENSIONS:
        known = {role: getattr(item.scores, key) for role, item in by_role.items()
                 if getattr(item.scores, key) is not None}
        low, high = (min(known.values()), max(known.values())) if known else (None, None)
        dimensions[key] = ScoreDimensionSummary(
            mean=round(mean(known.values()), 3) if known else None, minimum=low, maximum=high,
            missing_roles=[role for role in ROLES if role not in known],
        )
        if known and high - low >= config.min_grade_spread:
            disagreements[key] = [role for role, value in known.items() if value in {low, high}]
    opposition = {role: item.rationale for role, item in by_role.items() if item.stance == "oppose"}
    supports = [role for role, item in by_role.items() if item.stance == "support"]
    if opposition and supports:
        disagreements["stance"] = [*opposition, *supports]
    return ScoreSummary(
        option_id=option.id, option_version=option.version, dimensions=dimensions,
        opposition=opposition, disagreements=disagreements,
        conditions={role: item.condition_ids for role, item in by_role.items() if item.condition_ids},
    )


def eligibility(board: Blackboard, option: Option, config: RunConfig) -> tuple:
    unknown_constraints = set(constraints(board)) - {
        row.constraint_id for row in option.hard_constraint_results if row.result == "PASS"
    }
    return (
        len(missing_core_goals(board, option)),
        bool(blocking_ids(board, option.id) or unknown_constraints),
        consensus(board, option.id) < config.min_consensus,
    )


def evaluate(board: Blackboard, config: RunConfig) -> None:
    candidates = [item for item in shortlisted(board) if item.status not in {
        "rejected", "merged", "superseded",
    } and all(row.result != "FAIL" for row in item.hard_constraint_results)]
    ledger = board.deliberation
    ledger.score_summaries = {item.id: summarize(board, item, config) for item in candidates}
    ready = {
        identifier: [dimension.mean for dimension in row.dimensions.values()]
        for identifier, row in ledger.score_summaries.items()
        if all(not dimension.missing_roles for dimension in row.dimensions.values())
    }
    levels = {item.id: eligibility(board, item, config) for item in candidates}
    dominated = defaultdict(list)
    for option_id, values in ready.items():
        for other_id, others in ready.items():
            if other_id == option_id or any(a > b for a, b in zip(levels[other_id], levels[option_id])):
                continue
            if all(a >= b for a, b in zip(others, values)) and any(
                a > b for a, b in zip(others, values)
            ):
                dominated[option_id].append(other_id)
    ledger.dominated_by = dict(dominated)


def targets(board: Blackboard, limit: int) -> dict[Role, list[str]]:
    ledger = board.deliberation
    if ledger.score_round >= limit:
        return {}
    return {
        role: options for role in ROLES if (options := [
            row.option_id for row in ledger.score_summaries.values()
            if row.option_id not in ledger.dominated_by
            and any(role in roles for dimension, roles in row.disagreements.items()
                    if dimension != "stance" or not decision_policy.enabled(board))
        ])
    }


def backing_text(option: Option, board: Blackboard) -> list[str]:
    return [option.approach, option.limitations, *option.features, *option.benefits,
            *option.implementation_path, *[item.reason for item in board.objections
                                           if item.option_id == option.id]]


def evidence_ids(board: Blackboard, option: Option) -> set[str]:
    related = {ref for a in option.assumptions for ref in a.evidence_ids}
    related.update(o.evidence_id for o in board.objections if o.option_id == option.id and o.evidence_id)
    return related & {item.id for item in board.evidence}


def changes(before: Assessment, after: Assessment) -> list[str]:
    result = [key for key in DIMENSIONS if getattr(before.scores, key) != getattr(after.scores, key)]
    if before.stance != after.stance:
        result.append("stance")
    if set(before.condition_ids) != set(after.condition_ids):
        result.append("condition_ids")
    return result


def validate_reassessment(
    board: Blackboard, role: Role, options: list[Option], reply: ReassessmentBatch,
) -> None:
    ids = [option.id for option in options]
    validate_score(board, Scorecard(assessments=[row.assessment for row in reply.options]), ids)
    known = {option.id: option for option in options}
    for row in reply.options:
        option = known[row.assessment.option_id]
        previous = role_scores(board, option)[role]
        if not set(row.evidence_ids) <= evidence_ids(board, option):
            raise ValueError("反馈重评只能引用目标方案已登记的相关证据。")
        if row.basis_quote and not any(row.basis_quote in text for text in backing_text(option, board)):
            raise ValueError("重评中的设计依据必须是当前方案或相关异议的原文。")
        if changes(previous, row.assessment) and not (
            row.evidence_ids or (row.basis_quote and len(row.basis_quote.strip()) >= 4)
        ):
            raise ValueError("改变评分或立场需要当前设计细节、异议或相关证据作为依据。")


def record_reassessment(
    board: Blackboard, role: Role, options: list[Option], reply: ReassessmentBatch,
) -> None:
    validate_reassessment(board, role, options, reply)
    known = {option.id: option for option in options}
    updates = {}
    for row in reply.options:
        option = known[row.assessment.option_id]
        previous = role_scores(board, option)[role]
        updated = row.assessment.model_copy(update={"option_version": option.version})
        updates[option.id] = updated
        board.deliberation.score_changes.append(ScoreChange(
            role=role, option_id=option.id, option_version=option.version, prior_version=previous.option_version,
            round_number=board.deliberation.score_round + 1, before=previous, after=updated,
            changed_dimensions=changes(previous, updated), reason=row.reason,
            basis_quote=row.basis_quote, evidence_ids=row.evidence_ids,
        ))
    board.scores[role] = Scorecard(
        assessments=[updates.get(item.option_id, item) for item in board.scores[role].assessments],
    )

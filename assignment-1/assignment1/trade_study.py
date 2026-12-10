from __future__ import annotations

import re
from collections import defaultdict
from difflib import SequenceMatcher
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


_PUNCT_SPACE = re.compile(
    r"[\s\u3000，。！？；：、,.;:!?\"'“”‘’`（）()【】\[\]《》<>《》—\-…·~～]+"
)


def _normalize_text(text: str) -> str:
    """去掉空白与中英文标点，便于容忍模型摘录时的格式差异。"""
    return _PUNCT_SPACE.sub("", text or "")


def _best_partial_ratio(short: str, long: str) -> float:
    """短摘录对长原文的局部相似度（滑窗取最大），避免被长度差拉低。"""
    if not short or not long:
        return 0.0
    if short in long:
        return 1.0
    if len(long) <= len(short):
        return SequenceMatcher(None, short, long).ratio()
    best = 0.0
    step = max(1, len(short) // 4)
    for start in range(0, len(long) - len(short) + 1, step):
        window = long[start:start + len(short)]
        best = max(best, SequenceMatcher(None, short, window).ratio())
        if best >= 0.9:
            break
    return best


def _quote_grounded(quote: str | None, texts: list[str]) -> bool:
    """判断重评依据是否确实来自设计/异议原文。

    真实模型重评时常对原文做轻微改写或加标点，逐字子串匹配过于苛刻。这里按
    三层放行：① 原文逐字子串；② 规范化（去空白/标点）后的子串；③ 规范化后对
    局部片段的相似度 ≥ 0.75（滑窗比较，摘录需 ≥8 字）。三层均不满足仍判无依据，
    保留"不得编造原文"的底线。
    """
    if not quote or not quote.strip():
        return False
    stripped = quote.strip()
    normalized = _normalize_text(stripped)
    if len(normalized) < 4:
        return False
    for text in texts:
        if not text:
            continue
        candidate = _normalize_text(text)
        if stripped in text or (normalized and normalized in candidate):
            return True
        if len(normalized) >= 8 and _best_partial_ratio(normalized, candidate) >= 0.75:
            return True
    return False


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
        # 依据可来自：逐字原文 / 规范化（去标点空白）原文 / 高相似改写 / 已登记证据。
        # 真实模型重评时经常改写而非逐字摘录，逐字匹配会稳定误判为无效输出。
        grounded = _quote_grounded(row.basis_quote, backing_text(option, board))
        has_quote_basis = grounded and len((row.basis_quote or "").strip()) >= 4
        if row.basis_quote and not grounded and not row.evidence_ids:
            raise ValueError("重评中的设计依据必须来自当前方案或相关异议的原文，或引用已登记证据。")
        if changes(previous, row.assessment) and not (row.evidence_ids or has_quote_basis):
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

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from statistics import mean

from pydantic import Field

from assignment1 import decision_policy
from assignment1.deliberation import (
    blocking_ids,
    condition_status,
    consensus,
    shortlisted,
    validate_score,
)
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
    original_quote: Text | None = None
    interpretation: Text | None = None
    source_id: Text | None = None
    source_version: int | None = Field(default=None, ge=1)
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


def sources(option: Option, board: Blackboard) -> dict[str, list[str]]:
    design = [option.title, option.value, option.approach, option.limitations, *option.features,
              *option.benefits, *option.implementation_path, option.estimated_cost, option.validation_plan]
    return {
        option.id: [x for x in design if x],
        **{x.id: [x.reason] for x in board.objections
           if x.option_id == option.id and x.option_version == option.version},
    }


def backing_text(option: Option, board: Blackboard) -> list[str]:
    return [text for group in sources(option, board).values() for text in group]


# Preserve decimal points, signs, inequalities, percent and units across punctuation cleanup.
_PUNCT_SPACE = re.compile(r"""[\s,。!?;:、"'“”‘’（）()\[\]【】《》…·]+|(?<!\d)\.|\.(?!\d)""")
_PROTECTED = re.compile(
    r"禁止|严禁|必须|必需|强制|可选|允许|仅限|只能|仅能|至少|至多|最多|最少|"
    r"不超过|不少于|不低于|不高于|大于|小于|超过|低于|高于|以上|以下|以内|等于|"
    r"不得|不能|无需|不|未|无|否|拒绝|排除|免|须|需|可|应|"
    r"must|optional|required|forbidden|never|not|cannot|only|"
    r"[<>≤≥=≠±%+\-]+|[零〇一二三四五六七八九十百千万亿两]+(?=秒|分|时|天|次|人|个|元)|"
    r"\d+(?:\.\d+)?(?:[a-zA-Z]+|万|亿|毫秒|分钟|小时|秒|分|天|周|月|年|次|人|元|个|条|页|米|字节|并发)?",
    re.I,
)
_CLAUSE_SPLIT = re.compile(r"[，,；;。！？!?、\n]")


def _normalize_text(text: str) -> str:
    return _PUNCT_SPACE.sub("", unicodedata.normalize("NFKC", text or ""))


def _signature(text: str):
    return [token.replace("只能", "仅能") for token in _PROTECTED.findall(text)]


def _best_partial_ratio(short: str, long: str) -> float:
    """短摘录对长原文的局部相似度（滑窗取最大），避免被长度差拉低。"""
    if not short or not long or _signature(short) != _signature(long):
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


def _bigram_coverage(quote: str, text: str) -> float:
    """去重二字片段命中率：容忍模型用原文术语重组句子，纯编造命中率低。"""
    bigrams = {quote[i:i + 2] for i in range(len(quote) - 1)}
    if not bigrams:
        return 0.0
    hit = sum(1 for gram in bigrams if gram in text)
    return hit / len(bigrams)


def _clauses_grounded(quote: str, text: str) -> bool:
    candidate = _normalize_text(text)
    clauses = [_normalize_text(s) for s in _CLAUSE_SPLIT.split(quote) if s.strip()]
    if not clauses or _signature(_normalize_text(quote)) != _signature(candidate):
        return False
    for clause in clauses:
        if clause in candidate:
            continue
        if len(clause) < 4 or _bigram_coverage(clause, candidate) < 0.5:
            return False
    return True


def _exact_span(quote: str, source: str) -> bool:
    # A literal substring may still truncate a negation, comparator, number or unit.
    for match in re.finditer(re.escape(quote), source):
        left, right = match.span()
        if any(m.start() < left < m.end() or m.start() < right < m.end()
               for m in _PROTECTED.finditer(source)):
            continue
        if (any(m.end() == left for m in _PROTECTED.finditer(source))
                or re.search(r"(?:不|禁止|不得|不能|无需|未)(?:直接|允许|再|强制|提供|需要|默认|可以|会)$", source[:left])):
            continue
        if re.match(r"以上|以下|以内", source[right:]):
            continue
        return True
    return False


def _quote_grounded(quote: str | None, texts: list[str], *, strict: bool = False) -> bool:
    if not quote or len(q := _normalize_text(quote)) < 4:
        return False
    for text in texts:
        source = _normalize_text(text)
        if _exact_span(q, source):
            if not strict or quote.strip() in text or re.sub(r"\s", "", quote) in re.sub(r"\s", "", text):
                return True
        if strict or len(q) < 8 or q in source:
            continue
        # Never allow approximate matching to move a negation or alter a quantity.
        if any(x != "仅能" for x in _signature(q) + _signature(source)):
            continue
        if _clauses_grounded(quote, text) and (
            _best_partial_ratio(q, source) >= 0.75 or _bigram_coverage(q, source) >= 0.65
        ):
            return True
    return False


def evidence_ids(board: Blackboard, option: Option) -> set[str]:
    related = {ref for a in option.assumptions for ref in a.evidence_ids}
    related.update(o.evidence_id for o in board.objections if o.option_id == option.id
                   and o.option_version == option.version and o.evidence_id)
    return related & {item.id for item in board.evidence}


def changes(before: Assessment, after: Assessment) -> list[str]:
    result = [key for key in DIMENSIONS if getattr(before.scores, key) != getattr(after.scores, key)]
    if before.stance != after.stance:
        result.append("stance")
    if set(before.condition_ids) != set(after.condition_ids):
        result.append("condition_ids")
    return result


def _valid_condition_ids(board: Blackboard, option: Option) -> set[str]:
    """该方案当前合法的异议/条件编号（模型常误当成 evidence_ids 填入）。"""
    return set(condition_status(board, option.id))


def validate_reassessment(
    board: Blackboard, role: Role, options: list[Option], reply: ReassessmentBatch,
) -> None:
    ids = [option.id for option in options]
    validate_score(board, Scorecard(assessments=[row.assessment for row in reply.options]), ids)
    known = {option.id: option for option in options}
    for row in reply.options:
        option = known[row.assessment.option_id]
        previous = role_scores(board, option).get(role)
        if not previous or option not in board.options:
            raise ValueError("重评缺少当前候选版本的原始评分")
        registered = evidence_ids(board, option)
        # 真实模型常把 condition_ids（OBJ-xxx / 约束编号）误填进 evidence_ids。
        # 这类误填不影响重评依据本身，就地剔除后再校验，避免误判为"引用未登记证据"。
        conditions = _valid_condition_ids(board, option)
        cleaned = [e for e in row.evidence_ids if e not in conditions]
        if cleaned != row.evidence_ids:
            row.evidence_ids = cleaned
        if not set(row.evidence_ids) <= registered:
            raise ValueError("反馈重评只能引用目标方案已登记的相关证据。")

        if not any(key != "condition_ids" for key in changes(previous, row.assessment)):
            # Unverified commentary must not become a recorded citation.
            if row.source_id or row.original_quote or row.basis_quote:
                allowed = sources(option, board)
                if not any((not row.source_id or row.source_id == ref)
                           and row.source_version in (None, option.version)
                           and (not row.original_quote or _quote_grounded(row.original_quote, texts, strict=True))
                           and (not row.basis_quote or _quote_grounded(row.basis_quote, texts))
                           for ref, texts in allowed.items()):
                    row.source_id = row.original_quote = row.basis_quote = None
            continue
        if (option not in board.options or previous.option_version != option.version
                or row.source_version not in (None, option.version)
                or ("option_version" in row.assessment.model_fields_set
                    and row.assessment.option_version != option.version)):
            raise ValueError("重评依据不属于当前版本")
        allowed = sources(option, board)
        if row.source_id and row.source_id not in allowed:
            raise ValueError("重评引用来源不属于当前候选")
        if not (row.original_quote or row.basis_quote or row.evidence_ids):
            raise ValueError("调整评分或立场需要当前设计原文、异议或已登记证据作为依据。")
        if row.original_quote or row.basis_quote:
            match = next((ref for ref, texts in allowed.items()
                          if (not row.source_id or ref == row.source_id)
                          and (not row.original_quote or _quote_grounded(row.original_quote, texts, strict=True))
                          and (not row.basis_quote or _quote_grounded(row.basis_quote, texts))), None)
            if not match:
                raise ValueError("重评引用与当前设计原文或异议不符，解释请填 interpretation")
            row.source_id = match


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
            basis_quote=row.basis_quote, evidence_ids=row.evidence_ids, original_quote=row.original_quote,
            interpretation=row.interpretation, source_id=row.source_id,
        ))
    board.scores[role] = Scorecard(
        assessments=[updates.get(item.option_id, item) for item in board.scores[role].assessments],
    )

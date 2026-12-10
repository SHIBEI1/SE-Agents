from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal

from pydantic import Field

from assignment1.chat import UNDECIDED
from assignment1.options import core, next_id, normalized
from integration.schemas import (
    Blackboard,
    Decision,
    DesignQuestion,
    DivergenceQuality,
    ExplorationChoice,
    ExplorationDimension,
    OptionSeed,
    ProblemEntry,
    ProblemFrame,
    ProblemObservation,
    Record,
    RunConfig,
    ShortText,
    Text,
)


class ProblemPerspective(Record):
    observations: list[ProblemObservation] = Field(min_length=1, max_length=24)
    ambiguity: Text | None = None


class ChoiceSeed(Record):
    label: ShortText
    mechanism: Text


class DimensionSeed(Record):
    label: ShortText
    reason: Text
    choices: list[ChoiceSeed] = Field(min_length=2, max_length=5)


class ScopeConflict(Record):
    source_id: str
    quote: Text


class UserDecisionNeed(Record):
    category: Literal["core_goal", "product_direction", "missing_fact", "authorization"]
    reason: Text
    source_id: str
    quote: Text


class ProblemDefinition(Record):
    observations: list[ProblemObservation] = Field(min_length=1, max_length=48)
    dimensions: list[DimensionSeed] = Field(min_length=1, max_length=8)
    question: DesignQuestion | None = None
    question_conflicts: list[ScopeConflict] = Field(default_factory=list, max_length=4)
    user_decision: UserDecisionNeed | None = None


NO_CONSTRAINT = {"暂无限制", "没有限制", "暂无额外限制", "没有额外限制", "无", "无限制"}
PREFERENCE = re.compile(r"^(偏好|首选|优先|希望|最好|尽量|可选|倾向)")
PREFIX = {
    "statement": "PS", "stakeholders": "ST", "scenarios": "SC", "pain_points": "PP",
    "goals": "PG", "non_goals": "NG", "hard_constraints": "HC", "soft_constraints": "SO",
    "preferences": "PF", "assumptions": "PA", "success_criteria": "AC",
}


def source_texts(board: Blackboard) -> dict[str, str]:
    sources = {"USER-IDEA": board.idea}
    if board.design_reference:
        sources["USER-DESIGN-SPEC"] = board.design_reference.text
    if board.frame:
        for field, ref in (("audience", "USER-AUDIENCE"), ("goal", "USER-GOAL"),
                           ("constraints", "USER-SCOPE")):
            value = getattr(board.frame, field)
            if value != UNDECIDED[field]:
                sources[ref] = value
    sources.update({
        item.id: item.value["reply"] for item in board.decisions
        if item.kind == "design_clarify" and item.value.get("problem_clarification")
        and not (board.deliberation.delegated_decisions and item.value.get("autonomous"))
    })
    sources.update({
        item.id: item.value["feedback"] for item in board.decisions
        if item.kind == "proposal_confirm" and item.value.get("impact", {}).get("scope") in {"goal", "scope"}
    })
    return sources


def current_clarification(board: Blackboard) -> Decision | None:
    return next((
        item for item in reversed(board.decisions)
        if item.kind == "design_clarify" and item.value.get("problem_clarification")
        and item.value.get("problem_generation", 1) == board.deliberation.generation
        and item.value.get("reply", "").rstrip("。！!") != "你决定"
    ), None)


def apply_confirmed_scope(board: Blackboard, decision: Decision) -> None:
    ledger = board.deliberation
    problem = ledger.problem
    ledger.problem_history.append(problem.model_copy(deep=True))
    reply = decision.value["reply"]
    inferred = ledger.delegated_decisions and bool(
        decision.value.get("autonomous") or decision.value.get("accepted_default")
    )
    goal = ProblemEntry(
        id=next_id(board, PREFIX["goals"], len(problem.goals) + 1), category="goals", text=reply,
        origin="inference" if inferred else "user", source_ids=["USER-IDEA"] if inferred else [decision.id],
        quote=None if inferred else reply, inference_reason=decision.reason if inferred else None,
    )
    goals = list(problem.goals) if inferred else [item for item in problem.goals if item.origin == "user"]
    if not any(normalized(item.text) == normalized(reply) for item in goals):
        goals.append(goal)
    ledger.problem = problem.model_copy(update={
        "version": problem.version + 1, "goals": goals,
        "source_ids": sorted({*problem.source_ids, decision.id}),
    })
    ledger.problem_question = None
    ledger.problem_ambiguity.clear()


def validate_observations(
    observations: list[ProblemObservation], sources: dict[str, str], view_ids=(),
) -> None:
    for item in observations:
        ids = set(item.source_ids)
        if len(ids) != len(item.source_ids) or not ids <= (sources.keys() | set(view_ids)):
            raise ValueError("问题分析引用了不存在或重复的来源编号。")
        if item.origin == "user":
            if not item.quote or item.text != item.quote or not any(
                item.quote in sources[ref] for ref in ids & sources.keys()
            ):
                raise ValueError("标为用户事实的文字必须是引用来源中的原文。")
        elif item.quote:
            raise ValueError("推断与假设应注明来源，不能标注为用户原文。")
        if item.category == "hard_constraints" and item.origin != "user":
            raise ValueError("只有用户明确给出的限制可以登记为硬约束。")
        if item.category == "assumptions" and item.origin != "hypothesis":
            raise ValueError("待核查假设必须使用 hypothesis 来源类型。")


def ground_observations(
    observations: list[ProblemObservation], sources: dict[str, str], view_ids=(),
) -> list[ProblemObservation]:
    """Keep only verbatim user facts and make unproven interpretations explicit."""
    result = []
    seen = set()
    counts = defaultdict(int)
    for item in observations:
        if item.origin == "user":
            user_refs = [ref for ref in item.source_ids if ref in sources]
            alternatives = [text.strip("“”‘’\"") for text in (item.quote, item.text) if text]
            original = next((
                text for text in alternatives
                if text and any(text in sources[ref] for ref in user_refs)
            ), None)
            if original:
                item = item.model_copy(update={"text": original, "quote": original})
            elif item.category == "hard_constraints":
                continue
            else:
                item = item.model_copy(update={"origin": "inference", "quote": None})
        if item.category == "assumptions":
            item = item.model_copy(update={"origin": "hypothesis", "quote": None})
        elif item.category == "hard_constraints" and item.origin != "user":
            item = item.model_copy(update={"category": "soft_constraints", "quote": None})
        elif item.origin != "user" and item.quote:
            item = item.model_copy(update={"quote": None})
        key = item.category, normalized(item.text)
        limit = 1 if item.category == "statement" else 4
        if key not in seen and counts[item.category] < limit:
            result.append(item)
            seen.add(key)
            counts[item.category] += 1
    validate_observations(result, sources, view_ids)
    return result


def validate_definition(board: Blackboard, definition: ProblemDefinition) -> None:
    sources = source_texts(board)
    validate_observations(
        definition.observations, sources,
        [f"VIEW-{role}" for role in board.deliberation.problem_views],
    )
    if sum(item.category == "statement" for item in definition.observations) != 1:
        raise ValueError("问题定义必须包含一条核心问题陈述。")
    if definition.question_conflicts and (
        definition.question is None or len({normalized(item.quote) for item in definition.question_conflicts}) < 2
        or any(item.quote not in sources.get(item.source_id, "") for item in definition.question_conflicts)
    ):
        raise ValueError("仍需人工裁决的范围冲突必须引用两条不同的用户原文。")
    need = definition.user_decision
    if need and (definition.question is None or need.source_id not in sources
                 or need.quote not in sources[need.source_id]):
        raise ValueError("用户专属事项须说明原因并绑定用户原文。")
    labels = [normalized(item.label) for item in definition.dimensions]
    if not all(labels) or len(set(labels)) != len(labels):
        raise ValueError("探索维度必须可区分。")
    for dimension in definition.dimensions:
        labels = {normalized(c.label) for c in dimension.choices}
        mechanisms = {normalized(c.mechanism) for c in dimension.choices}
        if "" in labels | mechanisms or min(len(labels), len(mechanisms)) != len(dimension.choices):
            raise ValueError("同一个维度的选择需要不同的标签和机制。")


def explicit_fields(board: Blackboard) -> list[ProblemObservation]:
    sources = source_texts(board)
    values = []
    for ref, category in [("USER-AUDIENCE", "stakeholders"), ("USER-GOAL", "goals")]:
        if ref in sources:
            values.append(ProblemObservation(
                category=category, text=sources[ref], source_ids=[ref],
                origin="user", quote=sources[ref],
            ))
    for value in re.split(r"[;\n；]", sources.get("USER-SCOPE", "")):
        text = value.strip()
        if text and text not in NO_CONSTRAINT:
            values.append(ProblemObservation(
                category="preferences" if PREFERENCE.match(text) else "hard_constraints",
                text=text, origin="user", source_ids=["USER-SCOPE"], quote=text,
            ))
    return values


def record_definition(board: Blackboard, definition: ProblemDefinition) -> None:
    validate_definition(board, definition)
    ledger = board.deliberation
    fields = defaultdict(list)
    origins = {"user": 0, "inference": 1, "hypothesis": 2}
    for item in sorted([*explicit_fields(board), *definition.observations],
                       key=lambda entry: origins[entry.origin]):
        category = item.category
        if category == "hard_constraints" and PREFERENCE.match(item.text):
            category = "preferences"
        current = fields[category]
        if any(
            normalized(prior.text) == normalized(item.text)
            or (category == "hard_constraints" and normalized(item.text) in normalized(prior.text))
            for prior in current
        ):
            continue
        current.append(ProblemEntry(
            **item.model_dump(exclude={"category"}), category=category,
            id=f"HC-{len(current) + 1:02}" if category == "hard_constraints"
            else next_id(board, PREFIX[category], len(current) + 1),
        ))
    if ledger.delegated_decisions:
        for category, entries in fields.items():
            fields[category] = [
                entry.model_copy(update={"inference_reason": (
                    entry.inference_reason or ("根据用户描述和独立需求分析推断。"
                                              if entry.origin == "inference" else "需要核查的项目事实。")
                )}) if entry.origin != "user" else entry
                for entry in entries
            ]
    statement = fields.pop("statement")[0]
    ledger.problem = ProblemFrame(
        problem_id=next_id(board, "PRB", 1), version=ledger.problem_round,
        problem_statement=statement,
        source_ids=sorted({
            ref for entry in [statement, *(e for rows in fields.values() for e in rows)]
            for ref in entry.source_ids
        }),
        **{category: fields[category] for category in PREFIX if category != "statement"},
    )
    ledger.exploration_dimensions = []
    for index, seed in enumerate(definition.dimensions, start=1):
        identifier = next_id(board, "DIM", index)
        ledger.exploration_dimensions.append(ExplorationDimension(
            id=identifier, label=seed.label, reason=seed.reason,
            choices=[
                ExplorationChoice(id=f"{identifier}-CH-{offset:02}", **choice.model_dump())
                for offset, choice in enumerate(seed.choices, start=1)
            ],
        ))
    has_goal = any(item.origin != "hypothesis" for item in ledger.problem.goals)
    sources = source_texts(board)
    has_scope = "USER-SCOPE" in sources
    clarified = current_clarification(board)
    uncertain = len(ledger.problem_ambiguity) >= 2 or (not has_scope and ledger.problem_ambiguity)
    if clarified and has_goal and not definition.question_conflicts:
        uncertain = False
    needs_confirmation = bool(definition.question_conflicts or definition.user_decision or not has_goal)
    question = definition.question if uncertain or needs_confirmation else None
    if question is None and (not has_goal or (uncertain and len(ledger.problem_ambiguity) >= 2)):
        question = DesignQuestion(
            question="你希望首版软件具体解决哪个问题，哪些功能应排除？",
            impact="回答会用于确定首版的目标与范围。",
            default=(
                f"围绕「{(board.frame.goal if 'USER-GOAL' in sources else board.idea)[:260]}」"
                "先做能体验核心用户流程的最小版本。推迟次要功能，未明确的范围和限制留作待确认项。"
            ),
        )
    ledger.problem_question = question.model_dump() if question else None
    if question and ledger.delegated_decisions and needs_confirmation:
        ledger.problem_question["requires_user_input"] = True
        ledger.problem_question["conflicts"] = [item.model_dump() for item in definition.question_conflicts]
        if not question.options and definition.question_conflicts:
            ledger.problem_question["options"] = [item.quote[:120] for item in definition.question_conflicts][:3]
        if definition.user_decision:
            ledger.problem_question["user_decision"] = definition.user_decision.model_dump()


def problem_items(board: Blackboard) -> dict[str, str]:
    problem = board.deliberation.problem if board.deliberation else None
    if not problem:
        return {}
    entries = [problem.problem_statement, *problem.scenarios, *problem.pain_points, *problem.goals]
    return {item.id: item.text for item in entries}


def core_goals(board: Blackboard) -> list[ProblemEntry]:
    ledger = board.deliberation
    if not ledger or not ledger.problem:
        return []
    goals = ledger.problem.goals
    if not ledger.delegated_decisions:
        return goals
    return [item for item in goals if item.origin == "user"] or [
        item for item in goals if item.origin == "inference"
    ]


def missing_core_goals(board: Blackboard, option: OptionSeed) -> list[str]:
    return [item.id for item in core_goals(board) if item.id not in option.addressed_problem_ids]


def validate_option(board: Blackboard, option: OptionSeed) -> None:
    if not board.deliberation or not board.deliberation.problem:
        return
    dims = {row.id: {c.id for c in row.choices} for row in board.deliberation.exploration_dimensions}
    if any(choice not in dims.get(dim, ()) for dim, choice in option.exploration_choices.items()):
        raise ValueError("候选方案选择了不存在或不属于该维度的探索选项。")
    refs = set(option.addressed_problem_ids)
    known = problem_items(board)
    if not refs <= known.keys() or len(refs) != len(option.addressed_problem_ids):
        invalid = sorted(refs - known.keys())
        raise ValueError(
            f"候选方案的问题编号无效或重复。无效编号：{'、'.join(invalid) or '无'}。"
            f"addressed_problem_ids 只能从 {'、'.join(known)} 中选择，每个编号只写一次。"
            "异议 OBJ、决策 DEC 和约束 HC 编号不属于问题覆盖编号。"
        )


def grounded_option(board: Blackboard, option: OptionSeed) -> OptionSeed:
    if not board.deliberation or not board.deliberation.problem:
        return option
    dimensions = {row.id: {c.id for c in row.choices} for row in board.deliberation.exploration_dimensions}
    known = problem_items(board)
    return option.model_copy(update={
        "exploration_choices": {
            dim: choice for dim, choice in option.exploration_choices.items() if choice in dimensions.get(dim, ())
        },
        "addressed_problem_ids": list(dict.fromkeys(ref for ref in option.addressed_problem_ids if ref in known)),
    })


def prioritize_independent_options(board: Blackboard, limit: int) -> None:
    origins = {item.id: item.author for item in board.claims}
    ordered = []
    for role in board.divergence_notes:
        offered = [
            item for item in board.options if role in {origins[ref] for ref in item.claim_ids}
        ]
        offered.sort(key=lambda item: (
            -len(item.addressed_problem_ids), -len(item.exploration_choices), item.id,
        ))
        ordered.extend(item.id for item in offered[:limit])
    kept = set(ordered)
    for option in board.options:
        if option.id not in kept:
            option.status = "superseded"
            option.elimination_reason = "此方向保留为历史候选，首轮分析优先覆盖更多已登记目标的方向。"


def complete_candidate(option: OptionSeed) -> bool:
    return bool(
        option.addressed_problem_ids and option.exploration_choices and option.validation_plan
        and option.implementation_path and option.estimated_cost
    )


def review_candidates(board: Blackboard, limit: int) -> list[str]:
    viable = [item for item in board.options if item.status in {"active", "conditional", "selected"}]
    if len(viable) <= limit:
        return [item.id for item in viable]
    problem = board.deliberation.problem if board.deliberation else None
    goals = {item.id for item in core_goals(board)}
    selected = []
    covered_problems = set()
    covered_choices = set()
    while viable and len(selected) < limit:
        best = min(viable, key=lambda item: (
            len(goals - set(item.addressed_problem_ids)),
            item.status == "conditional",
            bool(problem and not complete_candidate(item)),
            -len(set(item.addressed_problem_ids) - covered_problems),
            -len(set(item.exploration_choices.values()) - covered_choices),
            any(a.critical and a.status != "supported" for a in item.assumptions),
            item.id,
        ))
        viable.remove(best)
        selected.append(best.id)
        covered_problems.update(best.addressed_problem_ids)
        covered_choices.update(best.exploration_choices.values())
    return selected


def quality(board: Blackboard, config: RunConfig) -> DivergenceQuality:
    ledger = board.deliberation
    viable = [option for option in board.options if option.status in {"active", "conditional", "selected"}]
    distinct = len({core(item) for item in viable})
    problem_coverage = {
        ref: [item.id for item in viable if ref in item.addressed_problem_ids]
        for ref in problem_items(board)
    }
    dimension_coverage = {
        dim.id: list(dict.fromkeys(
            item.exploration_choices[dim.id] for item in viable if dim.id in item.exploration_choices
        )) for dim in ledger.exploration_dimensions
    }
    goals = [row.id for row in core_goals(board)]
    if viable:
        most_aligned = max(viable, key=lambda item: len(set(item.addressed_problem_ids) & set(goals)))
        missing = [ref for ref in goals if ref not in most_aligned.addressed_problem_ids]
    else:
        missing = goals
    uncovered = [ref for ref, choices in dimension_coverage.items() if not choices]
    incomplete = [item.id for item in viable if not complete_candidate(item)]
    goal_ids = set(goals)
    complete_aligned = any(
        complete_candidate(item) and goal_ids.issubset(item.addressed_problem_ids) for item in viable
    )
    pending = [
        a.id for item in viable for a in item.assumptions if a.critical and a.status != "supported"
    ]
    low_count = distinct < config.min_distinct_options
    needs = bool(low_count or missing or uncovered or not complete_aligned)
    reason = "覆盖要求已满足，存在涵盖全部目标的完整候选。"
    if needs:
        notes = []
        if low_count:
            notes.append(f"实质不同的有效候选有 {distinct} 个，探索目标为 {config.min_distinct_options} 个")
        if not viable and board.options:
            notes.append("当前没有通过可行性筛查的候选")
        if missing:
            notes.append(f"核心目标尚缺覆盖 {'、'.join(missing)}")
        if uncovered:
            notes.append(f"尚未探索维度 {'、'.join(uncovered)}")
        if incomplete:
            notes.append(f"缺少验证路径或探索信息 {'、'.join(incomplete)}")
        if viable and not complete_aligned:
            notes.append("尚无同时覆盖全部目标和具备验证路径的候选")
        reason = "。".join(notes) + "。"
    elif incomplete:
        reason += f"资料欠缺的候选已登记 {'、'.join(incomplete)}。"
    return DivergenceQuality(
        candidate_ids=[item.id for item in viable], missing_problem_ids=missing,
        uncovered_dimension_ids=uncovered, incomplete_option_ids=incomplete,
        unverified_assumption_ids=pending, distinct_count=distinct,
        target_count=config.min_distinct_options, new_contributions=(
            sum(item.id in ledger.last_supplement_ids for item in viable)
            if ledger.supplement_round else distinct
        ),
        feasibility_failures=[item.id for item in board.options if item.status == "rejected"],
        coverage_by_problem=problem_coverage, coverage_by_dimension=dimension_coverage,
        reason=reason, needs_supplement=needs,
    )

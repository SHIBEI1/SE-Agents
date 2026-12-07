from __future__ import annotations

from itertools import combinations

from pydantic import Field

from assignment1.argumentation import option_ref, record_event
from assignment1.options import inherit_assumptions
from integration.models import ModelRunner
from integration.schemas import Blackboard, Option, Record, SemanticRelation


class SemanticReview(Record):
    relations: list[SemanticRelation] = Field(max_length=24)


def compatible_choices(left: Option, right: Option) -> bool:
    a, b = left.exploration_choices, right.exploration_choices
    return all(a[ref] == b[ref] for ref in a.keys() & b.keys())


def validate_review(
    options: dict[str, Option], pairs: list[tuple[str, str]], reply: SemanticReview,
) -> None:
    ids = [(row.left_id, row.right_id) for row in reply.relations]
    if len(ids) != len(pairs) or set(ids) != set(pairs):
        raise ValueError("语义判断需逐条覆盖给定的候选编号对，顺序必须对应。")
    for row in reply.relations:
        if row.relationship != "DUPLICATE":
            if row.feature_matches:
                raise ValueError("只有重复方案需要列出一一对应的核心功能。")
            continue
        left, right = options[row.left_id], options[row.right_id]
        if not compatible_choices(left, right):
            raise ValueError("候选采用了互斥探索选项，不能合并为重复。")
        match_a = {left_index for left_index, _ in row.feature_matches}
        match_b = {right_index for _, right_index in row.feature_matches}
        if (
            len(row.feature_matches) != len(left.features) or len(left.features) != len(right.features)
            or match_a != set(range(1, len(left.features) + 1))
            or match_b != set(range(1, len(right.features) + 1))
        ):
            raise ValueError("重复候选的所有功能必须一一对应，不能丢失功能差异。")


def conservative_review(
    options: dict[str, Option], pairs: list[tuple[str, str]], reply: SemanticReview,
) -> SemanticReview:
    ids = [(row.left_id, row.right_id) for row in reply.relations]
    if len(ids) != len(pairs) or set(ids) != set(pairs):
        raise ValueError("语义判断需覆盖本批给定的实际候选编号对。")
    normalized = []
    for row in reply.relations:
        if row.relationship == "DUPLICATE":
            pair = (row.left_id, row.right_id)
            try:
                validate_review(options, [pair], SemanticReview(relations=[row]))
            except ValueError:
                row = row.model_copy(update={
                    "relationship": "DISTINCT",
                    "rationale": "选项记录或功能对应不足以确认等价，保留两种候选供后续判断。",
                    "feature_matches": [],
                })
        elif row.feature_matches:
            row = row.model_copy(update={"feature_matches": []})
        normalized.append(row)
    return SemanticReview(relations=normalized)


def identical_relation(left: Option, right: Option) -> SemanticRelation | None:
    def clean(text):
        return " ".join(text.split())

    a, b = [[clean(text) for text in item.features] for item in (left, right)]
    if (
        clean(left.approach) != clean(right.approach) or sorted(a) != sorted(b)
        or len(a) != len(set(a))
        or not compatible_choices(left, right)
    ):
        return None
    return SemanticRelation(
        left_id=left.id, right_id=right.id, left_version=left.version, right_version=right.version,
        relationship="DUPLICATE", rationale="程序核对两者的机制和功能文本相同，记录的探索选择兼容。",
        feature_matches=[(i, b.index(text) + 1) for i, text in enumerate(a, 1)],
    )


def current_relations(board: Blackboard) -> dict[frozenset[str], SemanticRelation]:
    versions = {item.id: item.version for item in board.options}
    return {frozenset((item.left_id, item.right_id)): item for item in board.deliberation.semantic_relations
            if versions.get(item.left_id) == item.left_version and versions.get(item.right_id) == item.right_version}


def merge_duplicates(board: Blackboard) -> None:
    known = current_relations(board)
    groups: list[list[Option]] = []
    for option in board.options:
        if option.status not in {"active", "conditional"}:
            continue
        group = next((items for items in groups if all(
            (relation := known.get(frozenset((member.id, option.id)))) is not None
            and relation.relationship == "DUPLICATE" and compatible_choices(member, option) for member in items
        )), None)
        if group is None:
            groups.append([option])
        else:
            group.append(option)
    for canonical, *duplicates in groups:
        for duplicate in duplicates:
            relation = known[frozenset((canonical.id, duplicate.id))]
            canonical.claim_ids = list(dict.fromkeys(canonical.claim_ids + duplicate.claim_ids))
            canonical.addressed_problem_ids = list(dict.fromkeys(
                canonical.addressed_problem_ids + duplicate.addressed_problem_ids
            ))
            canonical.exploration_choices = duplicate.exploration_choices | canonical.exploration_choices
            validation_plans = list(dict.fromkeys(filter(None, (canonical.validation_plan, duplicate.validation_plan))))
            validation_plan = "\n".join(validation_plans)
            if validation_plan and len(validation_plan) <= 2400:
                canonical.validation_plan = validation_plan
            if not canonical.implementation_path:
                canonical.implementation_path = duplicate.implementation_path.copy()
            if not canonical.estimated_cost:
                canonical.estimated_cost = duplicate.estimated_cost
            canonical.inherited_limitations = list(dict.fromkeys([
                *canonical.inherited_limitations, duplicate.limitations, *duplicate.inherited_limitations,
            ]))
            canonical.assumptions = inherit_assumptions(
                canonical.id, canonical.version, [*canonical.assumptions, *duplicate.assumptions],
                canonical.assumptions,
            )
            duplicate.status = "merged"
            duplicate.merged_into = canonical.id
            duplicate.elimination_reason = relation.rationale
            record_event(
                board, canonical, author="program", kind="COMBINE", relation="combines",
                targets=[option_ref(duplicate), *duplicate.claim_ids],
                content=f"{duplicate.id} 的来源与风险并入 {canonical.id}。",
                rationale=relation.rationale,
            )


def merge_identical(board: Blackboard) -> None:
    options = {item.id: item for item in board.options if item.status in {"active", "conditional"}}
    known = current_relations(board)
    for left, right in combinations(options, 2):
        if frozenset((left, right)) not in known and (same := identical_relation(options[left], options[right])):
            board.deliberation.semantic_relations.append(same)
    merge_duplicates(board)


def classify(board: Blackboard, model: ModelRunner) -> None:
    ledger = board.deliberation
    merge_identical(board)
    options = {item.id: item for item in board.options if item.status in {"active", "conditional"}}
    known = current_relations(board)
    pairs = [pair for pair in combinations(options, 2) if frozenset(pair) not in known]
    for offset in range(0, len(pairs), 24):
        batch = pairs[offset:offset + 24]
        targets = {ref for pair in batch for ref in pair}
        payload = {
            "pairs": batch,
            "options": {
                ref: options[ref].model_dump(include={
                    "title", "approach", "features", "limitations", "exploration_choices",
                }) for ref in options if ref in targets
            },
        }
        reply = model.run(
            "semantic_cluster", "tech", payload, SemanticReview,
            lambda value: conservative_review(options, batch, value),
        )
        ledger.semantic_relations.extend(row.model_copy(update={
            "left_version": options[row.left_id].version,
            "right_version": options[row.right_id].version,
        }) for row in conservative_review(options, batch, reply).relations)
    merge_duplicates(board)

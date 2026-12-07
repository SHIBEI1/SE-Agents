from __future__ import annotations

from collections import Counter

from integration.schemas import ROLES, Blackboard, ExplorationStrategy, Role, StrategyAllocation

GUIDANCE: dict[ExplorationStrategy, str] = {
    "conservative": "优先低成本、少外部依赖的可交付首版。",
    "innovative": "探索尚未覆盖的实现机制，说明它带来的实质变化。",
    "user_centric": "从缺口最大的用户场景出发设计，给出可观察的验收行为。",
    "reverse": "质疑默认流程与关键假设，给出实际可行的反向方案。",
    "combinational": "选择已有方向的可兼容机制，明确保留与放弃的能力。",
    "evidence_driven": "优先覆盖前提可核查的机制，写清材料或实验及失败条件。",
}

BASE: dict[Role, ExplorationStrategy] = {
    "pm": "conservative", "user": "user_centric", "tech": "innovative", "devil": "reverse",
}


def focus(board: Blackboard, covered: Counter, *, preferred=(), width=2) -> dict[str, str]:
    dimensions = board.deliberation.exploration_dimensions
    ranks = {item.id: i for i, item in enumerate(dimensions)}
    ordered = sorted(dimensions, key=lambda row: (
        row.id not in preferred, sum(covered[c.id] for c in row.choices), ranks[row.id],
    ))
    return {
        row.id: min(row.choices, key=lambda item: covered[item.id]).id for row in ordered[:width]
    }


def allocate(board: Blackboard, role, strategy, phase, round_number, choices):
    problem = board.deliberation.problem
    return StrategyAllocation(
        role=role, strategy=strategy, phase=phase, problem_id=problem.problem_id,
        problem_version=problem.version, round_number=round_number, focus=choices,
        reason=GUIDANCE[strategy],
    )


def register_independent(board: Blackboard) -> None:
    ledger = board.deliberation
    covered = Counter()
    for role in ROLES:
        strategy = BASE[role]
        if role == "devil" and ledger.problem.hard_constraints and ledger.problem.assumptions:
            strategy = "evidence_driven"
        planned = focus(board, covered)
        covered.update(planned.values())
        ledger.strategy_allocations.append(allocate(
            board, role, strategy, "diverge", 0, planned,
        ))


def independent_payload(board: Blackboard, role: Role) -> dict:
    ledger = board.deliberation
    if not ledger or not ledger.problem:
        return {}
    allocation = next((
        item for item in reversed(ledger.strategy_allocations)
        if item.phase == "diverge" and item.role == role and item.problem_id == ledger.problem.problem_id
        and item.problem_version == ledger.problem.version
    ), None)
    return request_context(allocation) if allocation else {}


def register_secondary(board: Blackboard, phase: str) -> StrategyAllocation:
    ledger = board.deliberation
    quality = ledger.divergence_quality if phase == "supplement_divergence" else None
    candidates = [item for item in board.options if item.status in {"active", "conditional"}]
    coverage = Counter(choice for item in candidates for choice in item.exploration_choices.values())
    if quality and quality.missing_problem_ids and candidates:
        role, strategy = "user", "user_centric"
    elif not candidates:
        role, strategy = "tech", "conservative"
    elif quality and quality.uncovered_dimension_ids:
        role, strategy = "tech", "innovative"
    elif quality and quality.unverified_assumption_ids:
        role, strategy = "devil", "evidence_driven"
    elif any(row.relationship == "COMPLEMENTARY" for row in ledger.semantic_relations):
        role, strategy = "tech", "combinational"
    else:
        role, strategy = "tech", "reverse"
    assignment = allocate(
        board, role, strategy, phase, ledger.supplement_round + 1 if quality else 0,
        focus(board, coverage, preferred=quality.uncovered_dimension_ids if quality else ()),
    )
    ledger.strategy_allocations.append(assignment)
    return assignment


def request_context(allocation: StrategyAllocation) -> dict:
    return {
        "exploration_strategy": allocation.strategy,
        "strategy_focus": allocation.focus,
        "strategy_guidance": allocation.reason,
    }

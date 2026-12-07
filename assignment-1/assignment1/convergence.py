from __future__ import annotations

from assignment1.argumentation import SUCCESSFULLY_CLOSED
from assignment1.deliberation import condition_status, consensus, rankings
from assignment1.options import constraints
from integration.schemas import (
    ROLE_NAMES,
    ROLES,
    Blackboard,
    CandidateDeliberation,
    ConvergenceResult,
    Objection,
    Option,
    RunConfig,
    digest,
)


def result(status, reason: str, option: Option | None = None, pending=()) -> ConvergenceResult:
    return ConvergenceResult(
        status=status, reason=reason, option_id=option.id if option else None,
        option_version=option.version if option else None, pending_ids=list(dict.fromkeys(pending)),
    )


def unresolved(board: Blackboard, option: Option, *, major_only: bool = True) -> list[Objection]:
    return [
        issue for issue in board.objections if issue.option_id == option.id
        and (not major_only or issue.severity == "major") and (
            issue.option_version != option.version or issue.status not in SUCCESSFULLY_CLOSED
        )
    ]


def constraint_pending(board: Blackboard, option: Option) -> list[str]:
    passed = {check.constraint_id for check in option.hard_constraint_results if check.result == "PASS"}
    return [ref for ref in constraints(board) if ref not in passed]


def assumption_pending(board: Blackboard, option: Option) -> list[str]:
    evidence = {item.id for item in board.evidence if item.judgment == "supported"}
    return [
        item.id for item in option.assumptions
        if item.critical and (item.status != "supported" or not (set(item.evidence_ids) & evidence))
    ]


def pending_options(board: Blackboard, *, only: set[str] | None = None) -> list[Option]:
    relevant = only if only is not None else set(board.shortlist) or None
    return [
        option for option in board.options
        if option.status not in {"rejected", "merged", "superseded"}
        and (relevant is None or option.id in relevant)
    ]


def outstanding_ids(board: Blackboard, *, only: set[str] | None = None) -> list[str]:
    refs = []
    for option in pending_options(board, only=only):
        refs.extend(issue.id for issue in unresolved(board, option, major_only=False))
        refs.extend(assumption_pending(board, option))
        refs.extend(constraint_pending(board, option))
    return list(dict.fromkeys(refs))


def unfinished_ids(board: Blackboard) -> list[str]:
    ledger = board.deliberation
    refs = outstanding_ids(board)
    if ledger.problem:
        if ledger.problem_question:
            refs.append(ledger.problem.problem_id)
        for option in pending_options(board):
            refs.extend(goal.id for goal in ledger.problem.goals if goal.id not in option.addressed_problem_ids)
    if ledger.divergence_quality:
        refs.extend(ledger.divergence_quality.missing_problem_ids)
        refs.extend(ledger.divergence_quality.uncovered_dimension_ids)
    return list(dict.fromkeys(refs))


def candidate_deliberation(board: Blackboard, option: Option) -> CandidateDeliberation:
    issues = [item for item in board.objections if item.option_id == option.id and item.severity == "major"]
    closed = {item.id for item in issues if item.option_version == option.version
              and item.status in SUCCESSFULLY_CLOSED}
    missing_goals = [goal.id for goal in board.deliberation.problem.goals
                     if goal.id not in option.addressed_problem_ids] if board.deliberation.problem else []
    # escalated 异议已交由 decision_gate 的人工裁决出口处理，不再作为程序侧阻塞，
    # 否则协商停滞升级为人工裁决后仍会被可行性门拦住、回到裸停 partial 的老路。
    blocking = [
        *(item.id for item in issues if item.id not in closed
          and item.status != "escalated"
          and item.kind not in {"factual", "requirement", "value"}),
        *(item.constraint_id for item in option.hard_constraint_results if item.result == "FAIL"),
        *(item.id for item in option.assumptions if item.critical and item.status == "refuted"),
        *missing_goals,
    ]
    unverified = set(assumption_pending(board, option))
    verified = closed | {item.id for item in option.assumptions if item.critical and item.id not in unverified}
    verified.update(item.constraint_id for item in option.hard_constraint_results if item.result == "PASS")
    stall = board.deliberation.candidate_deliberation.get(option.id)
    return CandidateDeliberation(
        option_version=option.version,
        blocking_ids=blocking,
        verified_ids=sorted(verified),
        stalled_rounds=stall.stalled_rounds if stall else 0,
        scoring_eligible=not blocking and option.status not in {"rejected", "merged", "superseded"},
    )


def progress(board: Blackboard) -> str:
    return digest({item.id: candidate_deliberation(board, item).verified_ids for item in pending_options(board)})


def update_candidates(board: Blackboard, reviewed: set[str] | None = None) -> None:
    ledger = board.deliberation
    tracked = set(board.shortlist) | ledger.candidate_deliberation.keys()
    for option in board.options:
        if tracked and option.id not in tracked:
            continue
        before = ledger.candidate_deliberation.get(option.id)
        current = candidate_deliberation(board, option)
        if before and set(current.verified_ids).difference(before.verified_ids):
            current.stalled_rounds = 0
        elif reviewed is not None and option.id in reviewed:
            current.stalled_rounds += 1
        ledger.candidate_deliberation[option.id] = current


def signoff_blockers(board: Blackboard, option: Option) -> list[str]:
    if (
        not board.proposal or board.proposal.option_id != option.id
        or board.review_snapshot_hash != digest(board.proposal.model_dump())
    ):
        return ["当前版本没有有效的签署快照。"]
    permitted = {ref for ref, verified in condition_status(board, option.id).items() if verified}
    permitted.update(assumption_pending(board, option))
    permitted.update(issue.id for issue in unresolved(board, option) if issue.kind == "factual")
    blockers = []
    for role in ROLES:
        signer = ROLE_NAMES[role]
        signature = board.signoffs.get(role)
        if signature is None:
            blockers.append(f"{signer}尚未签署。")
        elif signature.verdict == "reject":
            blockers.append(f"{signer}拒签。{signature.reason}")
        elif set(signature.condition_ids) - permitted or (
            signature.verdict == "conditional" and not signature.condition_ids
        ):
            blockers.append(f"{signer}的签署条件尚未满足。{signature.reason}")
    return blockers


class DeliberationController:
    def __init__(self, config: RunConfig):
        self.config = config

    def recommend(self, board: Blackboard) -> Option | None:
        options = {item.id: item for item in pending_options(board)
                   if candidate_deliberation(board, item).scoring_eligible}
        ranked = [
            row for row in rankings(board, self.config.weights)
            if row["option_id"] in options and row["option_id"] not in board.deliberation.dominated_by
        ]
        if not ranked:
            return None

        def key(row):
            option = options[row["option_id"]]
            issues = unresolved(board, option)
            assumptions = assumption_pending(board, option)
            constraints_left = constraint_pending(board, option)
            goal_misses = sum(
                goal.id not in option.addressed_problem_ids
                for goal in board.deliberation.problem.goals
            ) if board.deliberation.problem else 0
            return (
                goal_misses,
                bool(issues or assumptions or constraints_left),
                row["score"] is None or row["consensus"] < self.config.min_consensus,
                -(row["score"] or 0), -row["consensus"], option.id,
            )

        return options[min(ranked, key=key)["option_id"]]

    def evaluate(self, board: Blackboard, option: Option, *, signed: bool) -> ConvergenceResult:
        ledger = board.deliberation
        assumptions = assumption_pending(board, option)
        checks = constraint_pending(board, option)
        issues = unresolved(board, option)
        pending = [*checks, *assumptions, *(issue.id for issue in issues)]
        if option.status == "rejected":
            return result("INFEASIBLE", option.elimination_reason, option, pending)
        if ledger.problem:
            missing = [goal.id for goal in ledger.problem.goals if goal.id not in option.addressed_problem_ids]
            if missing:
                return result("STAGNATED", "当前候选版本未覆盖全部核心目标。", option, [*pending, *missing])
        if not board.frame or (
            board.frame.goal == "改善目标待确定"
            and (not ledger.problem or not ledger.problem.goals or ledger.problem_question)
        ):
            return result("HUMAN_REQUIRED", "核心目标尚未明确。", option, ["USER-GOAL", *pending])
        if any(issue.status == "escalated" for issue in issues):
            return result("HUMAN_REQUIRED", "存在需要人工裁决的价值或需求异议。", option, pending)
        if any(item.kind != "factual" for item in issues):
            previous = ledger.convergence
            status = (
                previous.status if previous and previous.status in {"STAGNATED", "BUDGET_EXHAUSTED"}
                else "STAGNATED"
            )
            return result(status, "本候选仍有未通过复核的重大异议。", option, pending)
        if signed and (blockers := signoff_blockers(board, option)):
            return result("STAGNATED", " ".join(blockers), option, pending)
        if pending:
            return result("CONDITIONAL", "硬约束或关键事实仍需验证。", option, pending)
        has_decision = any(
            item.selected_option == option.id and item.option_version == option.version
            and item.status != "superseded" for item in ledger.design_decisions
        )
        score = next(
            (row["score"] for row in rankings(board, self.config.weights) if row["option_id"] == option.id),
            None,
        )
        reasons = []
        if not has_decision:
            reasons.append("当前版本缺少设计决策")
        if score is None:
            reasons.append("当前版本评分不完整")
        if consensus(board, option.id) < self.config.min_consensus:
            reasons.append(f"有效支持未达到 {self.config.min_consensus:.0%}")
        if reasons:
            return result("STAGNATED", "；".join(reasons), option)
        if signed:
            return result("CONVERGED", "当前设计达到约束、异议、评分和签署门槛。", option)
        return result("CONTINUE", "当前候选可进入版本签署。", option)

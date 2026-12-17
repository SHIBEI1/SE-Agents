from __future__ import annotations

from assignment1 import decision_policy
from assignment1.argumentation import SUCCESSFULLY_CLOSED
from assignment1.deliberation import (
    condition_status,
    consensus,
    option_assessments,
    rankings,
    validate_signoff,
)
from assignment1.exploration import core_goals, missing_core_goals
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
    supported = {item.id for item in board.evidence if item.judgment == "supported"}
    passed = {
        check.constraint_id for check in option.hard_constraint_results
        if check.result == "PASS" and (not decision_policy.enabled(board) or (
            check.basis == "design" or (check.basis == "evidence" and set(check.evidence_ids) & supported)
        ))
    }
    return [ref for ref in constraints(board) if ref not in passed]


def assumption_pending(board: Blackboard, option: Option) -> list[str]:
    evidence = {item.id for item in board.evidence if item.judgment == "supported"}
    return [
        item.id for item in option.assumptions
        if item.critical and not (board.deliberation.practical_review
                                  and item.id in board.deliberation.post_build_validation_ids)
        and (item.status != "supported" or not (set(item.evidence_ids) & evidence))
    ]


def pending_options(board: Blackboard, *, only: set[str] | None = None) -> list[Option]:
    relevant = only if only is not None else set(board.shortlist) or None
    if board.deliberation and (f := board.deliberation.funnel_state) and f.round:
        active = set(f.active_candidates) - set(f.eliminated_candidates)
        relevant = active if relevant is None else active & relevant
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
            refs.extend(missing_core_goals(board, option))
    if ledger.divergence_quality:
        refs.extend(ledger.divergence_quality.missing_problem_ids)
        refs.extend(ledger.divergence_quality.uncovered_dimension_ids)
    return list(dict.fromkeys(refs))


def candidate_deliberation(board: Blackboard, option: Option) -> CandidateDeliberation:
    issues = [item for item in board.objections if item.option_id == option.id and item.severity == "major"]
    closed = {item.id for item in issues if item.option_version == option.version
              and item.status in SUCCESSFULLY_CLOSED}
    missing_goals = missing_core_goals(board, option)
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
    if decision_policy.enabled(board):
        blocked_issues = {item.id for item in unresolved(board, option, major_only=False)
                          if item.blocking_level == "P0" or item.hard_block_quote}
        blocking = [ref for ref in blocking if ref not in {item.id for item in issues}]
        blocking.extend(sorted(blocked_issues))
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
    if board.deliberation.practical_review:
        permitted.update(decision_policy.noncritical_fact_ids(board, option))
    if decision_policy.enabled(board):
        permitted.update(constraint_pending(board, option))
    permitted.update(issue.id for issue in unresolved(board, option) if issue.kind == "factual")
    blockers = []
    for role in ROLES:
        signer = ROLE_NAMES[role]
        signature = board.signoffs.get(role)
        if signature is None:
            blockers.append(f"{signer}尚未签署。")
        elif decision_policy.enabled(board) and not current_review(board, option, role):
            blockers.append(f"{signer}的审查缺少当前版本的依赖记录。")
        elif signature.verdict in {"reject", "block"}:
            blockers.append(f"{signer}拒签。{signature.reason}")
        elif set(signature.condition_ids) - permitted or (
            signature.verdict == "conditional" and not signature.condition_ids
        ):
            blockers.append(f"{signer}的签署条件尚未满足。{signature.reason}")
        elif decision_policy.enabled(board):
            try:
                validate_signoff(board, signature)
            except ValueError as exc:
                blockers.append(f"{signer}的签署无效。{exc}")
                continue
            if signature.verdict == "dissent" and not any(
                role in entry.value["review_roles"] for entry in decision_policy.current_decisions(board, option)
            ):
                blockers.append(f"{signer}的设计保留意见尚未完成裁决。")
    return blockers


def current_review(board: Blackboard, option: Option, role) -> bool:
    row = board.deliberation.review_bindings.get(role)
    review = board.signoffs.get(role)
    return bool(row and review and row.option_id == option.id and row.option_version == option.version
                and row.snapshot == board.review_snapshot_hash
                and row.review_digest == digest(review.model_dump())
                and row.dependencies == decision_policy.review_dependencies(board, option, role))


def get_eligible_candidates(board: Blackboard) -> dict[str, Option]:
    return {x.id: x for x in pending_options(board)
            if x.id in board.shortlist and candidate_deliberation(board, x).scoring_eligible
            and not any(o.blocking_level == "P0" or o.hard_block_quote
                        for o in unresolved(board, x, major_only=False))}


class DeliberationController:
    def __init__(self, config: RunConfig):
        self.config = config

    def recommend(self, board: Blackboard) -> Option | None:
        options = get_eligible_candidates(board) if board.deliberation.funnel_state else {
            item.id: item for item in pending_options(board)
            if candidate_deliberation(board, item).scoring_eligible
        }
        ranked = [
            row for row in rankings(board, self.config.weights)
            if row["option_id"] in options and row["option_id"] not in board.deliberation.dominated_by
        ]
        if not ranked and board.deliberation.funnel_state:
            ranked = [r for r in rankings(board, self.config.weights) if r["option_id"] in options]
        if not ranked:
            return None

        def key(row):
            option = options[row["option_id"]]
            issues = unresolved(board, option)
            assumptions = assumption_pending(board, option)
            constraints_left = constraint_pending(board, option)
            if decision_policy.enabled(board):
                return (
                    row["score"] is None or row["score"] < self.config.min_design_score,
                    bool(assumptions or constraints_left or any(item.kind == "factual" for item in issues)),
                    len(assumptions) + len(constraints_left),
                    -(row["score"] or 0), -row["consensus"], option.id,
                )
            return (
                len(missing_core_goals(board, option)),
                bool(issues or assumptions or constraints_left),
                row["score"] is None or row["consensus"] < self.config.min_consensus,
                -(row["score"] or 0), -row["consensus"], option.id,
            )

        return options[min(ranked, key=key)["option_id"]]

    def evaluate(self, board: Blackboard, option: Option, *, signed: bool) -> ConvergenceResult:
        if decision_policy.enabled(board):
            return self.preflight(board, option, signed=signed)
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
            reason = f"当前方案未通过签署，有 {len(blockers)} 项阻断。"
            return result("STAGNATED", reason, option, pending)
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

    def preflight(self, board: Blackboard, option: Option, *, signed: bool = False) -> ConvergenceResult:
        ledger = board.deliberation
        checks = constraint_pending(board, option)
        facts = assumption_pending(board, option)
        issues = unresolved(board, option, major_only=False)
        hard = [item.id for item in issues if item.blocking_level == "P0" or item.hard_block_quote]
        failed = [row.constraint_id for row in option.hard_constraint_results if row.result == "FAIL"]
        failed.extend(item.id for item in option.assumptions if item.critical and item.status == "refuted")
        if failed or option.status == "rejected":
            return result("INFEASIBLE", option.elimination_reason or "当前版本违反硬约束或关键事实已被反驳。",
                          option, [*failed, *hard])
        if hard:
            return result("STAGNATED", "硬性缺陷尚未修复或独立复核。", option, hard)
        if ledger.problem_question or not board.frame or not core_goals(board):
            return result("HUMAN_REQUIRED", "核心目标须先明确。", option, ["USER-GOAL"])
        missing = missing_core_goals(board, option)
        if missing:
            return result("STAGNATED", "当前版本未覆盖全部核心目标。", option, missing)
        tradeoffs = [item.id for item in issues if item.kind != "factual"
                     and item.blocking_level not in {"P2", "P3"}]
        if tradeoffs:
            return result("STAGNATED", "当前版本的重要设计取舍尚未处理。", option, tradeoffs)
        has_decision = any(item.selected_option == option.id and item.option_version == option.version
                           and item.status != "superseded" for item in ledger.design_decisions)
        if not has_decision or (ledger.frozen_option, ledger.frozen_version) != (option.id, option.version):
            return result("STAGNATED", "当前版本缺少有效的冻结决策。", option)
        score = next((row["score"] for row in rankings(board, self.config.weights)
                      if row["option_id"] == option.id), None)
        optional_facts = decision_policy.noncritical_fact_ids(board, option) if ledger.practical_review else set()
        pending = [*checks, *facts, *(item.id for item in issues
                                     if item.kind == "factual" and item.id not in optional_facts)]
        scoring_conditions = set(pending) | (
            set(ledger.post_build_validation_ids) if ledger.practical_review else set()
        )
        if score is None and scoring_conditions:
            rows = option_assessments(board, option.id)
            if len(rows) == len(ROLES) and all(
                row.stance == "conditional" and set(row.condition_ids).intersection(scoring_conditions)
                and all(getattr(row.scores, field) is not None for field in ("value", "cost", "fit"))
                for row in rows
            ):
                known = [(weight, grade) for row in rows for field, weight in self.config.weights.items()
                         if (grade := getattr(row.scores, field)) is not None]
                weight_total = sum(weight for weight, _ in known)
                score = sum(weight * grade for weight, grade in known) / weight_total if weight_total else None
        if score is None or score < self.config.min_design_score:
            return result("STAGNATED", "当前版本评分缺失或未达到质量门槛。", option, pending)
        if board.proposal and (
            board.proposal.option_id != option.id or board.proposal.option_version != option.version
        ):
            return result("STAGNATED", "方案草稿与当前候选版本不一致。", option)
        if signed:
            blockers = signoff_blockers(board, option)
            if blockers:
                return result("STAGNATED", f"当前方案有 {len(blockers)} 项签署阻断。", option, pending)
            conditions = condition_status(board, option.id)
            pending.extend(ref for review in board.signoffs.values() for ref in review.condition_ids
                           if not conditions.get(ref, False) and not (
                               ledger.practical_review and ref in optional_facts
                           ))
        if pending:
            return result("CONDITIONAL", "当前方案有待验证的约束、事实或签署条件。", option, pending)
        if signed:
            status = "ADJUDICATED" if decision_policy.current_decisions(board, option) else "CONVERGED"
            return result(status, "当前方案已通过硬约束、目标覆盖、评分及版本审查。", option)
        return result("CONTINUE", "当前候选可进入正式签署。", option)

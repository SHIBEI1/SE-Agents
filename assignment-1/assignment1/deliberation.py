from __future__ import annotations

from assignment1 import decision_policy
from assignment1.argumentation import SUCCESSFULLY_CLOSED, option_ref, record_event
from assignment1.exploration import core_goals
from assignment1.options import next_id, option_id
from integration.schemas import (
    DIMENSIONS,
    ROLES,
    Assessment,
    Assumption,
    AssumptionReview,
    Blackboard,
    Claim,
    Critique,
    Divergence,
    Objection,
    Option,
    Proposal,
    Role,
    Scorecard,
    Signoff,
    digest,
)


def cluster(replies: dict[Role, Divergence], board: Blackboard) -> None:
    groups: dict[str, Option] = {}
    first_claim = len(board.claims)
    for role in ROLES:
        if role not in replies:
            continue
        reply = replies[role]
        board.divergence_notes[role] = reply.note
        for seed in reply.options:
            key = digest(seed.model_dump())
            if key not in groups:
                identifier = option_id(board, len(groups) + 1)
                assumptions = [
                    Assumption(
                        **item.model_dump(), id=f"ASM-{identifier[4:]}-{index}", option_id=identifier
                    )
                    for index, item in enumerate(seed.assumptions, 1)
                ]
                groups[key] = Option(
                    **seed.model_dump(exclude={"assumptions"}),
                    id=identifier,
                    claim_ids=[],
                    assumptions=assumptions,
                )
            option = groups[key]
            claim = Claim(
                id=next_id(board, "CLM", len(board.claims) + 1),
                author=role,
                option_id=option.id,
                rationale=reply.note,
            )
            board.claims.append(claim)
            option.claim_ids.append(claim.id)
    board.options = list(groups.values())
    if board.deliberation:
        by_id = {item.id: item for item in board.options}
        for claim in board.claims[first_claim:]:
            option = by_id[claim.option_id]
            record_event(
                board, option, author=claim.author, kind="PROPOSE", relation="derives_from",
                targets=["USER-IDEA", claim.id], content=option.approach,
                rationale=claim.rationale,
            )


def shortlisted(board: Blackboard) -> list[Option]:
    return [item for item in board.options if item.id in board.shortlist]


def critique_input(board: Blackboard, options: list[Option] | None = None) -> dict:
    if options is None:
        options = shortlisted(board)
    ids = {option.id for option in options}
    payload = {
        "idea": board.idea,
        "frame": board.frame.model_dump(),
        "options": [item.model_dump() for item in options],
        "claims": [
            claim.model_dump() for claim in board.claims
            if claim.option_id in ids or (board.deliberation and any(
                claim.id in option.claim_ids for option in options
            ))
        ],
        "critical_ids": [a.id for option in options for a in option.assumptions if a.critical],
    }
    if board.deliberation and board.deliberation.problem:
        problem = board.deliberation.problem
        payload["problem"] = {
            name: [item.model_dump(include={"id", "text", "origin"}) for item in getattr(problem, name)]
            for name in ("goals", "non_goals", "hard_constraints", "success_criteria")
        }
        payload["options"] = [
            option.model_dump(include={
                "id", "version", "title", "approach", "features", "limitations", "assumptions",
                "addressed_problem_ids", "hard_constraint_results", "estimated_cost", "validation_plan",
            })
            for option in options
        ]
        payload["previous_versions"] = [
            item.model_dump(include={"id", "version", "approach", "features", "assumptions"})
            for item in board.deliberation.option_history if item.id in ids
            and any(option.id == item.id and option.version == item.version + 1 for option in options)
        ]
    return payload


def critique_targets(payload: dict, role: Role) -> dict:
    by_author = {}
    for claim in payload["claims"]:
        if claim["author"] != role:
            by_author.setdefault(claim["author"], claim["id"])
    return {
        **payload,
        "review_target_ids": list(by_author.values())[:2],
        "required_checked_assumption_ids": payload["critical_ids"] if role == "devil" else [],
    }


def validate_critique(
    role: Role, payload: dict, reply: Critique, *, allow_missing_checks: bool = False
) -> None:
    authors = {item["id"]: item["author"] for item in payload["claims"] if item["author"] != role}
    reviewed_ids = [item.claim_id for item in reply.reviews]
    if len(set(reviewed_ids)) != len(reviewed_ids) or any(
        ref not in authors for ref in reviewed_ids
    ):
        raise ValueError("无效、重复或属于自己的审查对象。")
    if len({authors[ref] for ref in reviewed_ids}) < min(2, len(set(authors.values()))):
        raise ValueError("审查必须覆盖至少两个其他作者。")
    options = {item["id"]: {a["id"] for a in item["assumptions"]} for item in payload["options"]}
    for item in reply.objections:
        if item.option_id not in options or (
            item.assumption_id and item.assumption_id not in options[item.option_id]
        ):
            raise ValueError("异议引用无效。")
    critical = set(payload["critical_ids"])
    checked = set(reply.checked_assumptions)
    expected = critical if role == "devil" else set()
    if not checked <= critical or (not allow_missing_checks and not expected <= checked):
        missing = "、".join(sorted(expected - checked)) or "无"
        invalid = "、".join(sorted(checked - critical)) or "无"
        raise ValueError(f"checked_assumptions 缺少必查编号：{missing}。超出本批的编号：{invalid}。")


def record_objections(
    board: Blackboard, assumption_reviews: dict[str, AssumptionReview], *,
    critiques: dict[Role, Critique] | None = None, options: list[Option] | None = None,
) -> None:
    if critiques is None:
        critiques = board.critiques
    if options is None:
        options = shortlisted(board)
    initial_count = len(board.objections)
    historical_count = len(board.deliberation.objection_history) if board.deliberation else 0
    versions = {item.id: item for item in board.options}
    for role in ROLES:
        if board.deliberation:
            claims = {item.id: item for item in board.claims}
            for review in critiques[role].reviews:
                claim = claims[review.claim_id]
                option = versions[claim.option_id]
                opposition = review.stance == "oppose"
                record_event(
                    board, option, author=role, kind="CHALLENGE" if opposition else "SUPPORT",
                    relation="attacks" if opposition else "supports", targets=[claim.id],
                    content=review.stance, rationale=review.reason,
                )
        for issue in critiques[role].objections:
            option = versions[issue.option_id]
            if decision_policy.enabled(board):
                duplicate = decision_policy.duplicate_issue(board, issue, option)
                if duplicate:
                    duplicate.reports.append({"role": role, "round": board.deliberation.negotiation_round,
                                              "version": option.version, "report": issue.model_dump()})
                    if role != duplicate.author and role not in duplicate.contributors:
                        duplicate.contributors.append(role)
                    continue
            if any(
                item.option_id == option.id and item.option_version == option.version
                and item.author == role and item.kind == issue.kind and item.reason == issue.reason
                and item.assumption_id == issue.assumption_id
                for item in board.objections
            ):
                continue
            board.objections.append(
                Objection(
                    **issue.model_dump(),
                    id=next_id(board, "OBJ", len(board.objections) + historical_count + 1),
                    author=role,
                    status="open" if board.deliberation else {
                        "value": "needs_human",
                        "factual": "needs_evidence",
                    }.get(issue.kind, "open"),
                    option_version=option.version,
                    target_ids=[option_ref(option), *([issue.assumption_id] if issue.assumption_id else [])]
                    if board.deliberation else [],
                )
            )
    for option in options:
        for assumption in option.assumptions:
            if not assumption.critical or any(
                item.kind == "factual"
                and item.severity == "major"
                and item.assumption_id == assumption.id
                for item in board.objections
            ):
                continue
            review = assumption_reviews.get(assumption.id)
            board.objections.append(
                Objection(
                    id=next_id(board, "OBJ", len(board.objections) + historical_count + 1),
                    author="devil" if review else "program",
                    option_id=option.id,
                    assumption_id=assumption.id,
                    kind="factual",
                    severity="major",
                    reason=review.reason if review else assumption.statement,
                    action=review.action if review else assumption.verification_plan,
                    status="open" if board.deliberation else "needs_evidence",
                    option_version=option.version,
                    target_ids=[option_ref(option), assumption.id] if board.deliberation else [],
                )
            )
    if board.deliberation:
        for issue in board.objections[initial_count:]:
            issue.created_round = board.deliberation.negotiation_round
            record_event(
                board, versions[issue.option_id], author=issue.author, kind="CHALLENGE",
                relation="attacks", targets=[issue.id, *issue.target_ids],
                content=issue.reason, rationale=issue.action,
            )


def condition_status(board: Blackboard, option_id: str) -> dict[str, bool]:
    option = next(item for item in board.options if item.id == option_id)
    supported = {item.id for item in board.evidence if item.judgment == "supported"}
    result = {
        item.id: item.status == "supported" and (
            not decision_policy.enabled(board) or bool(set(item.evidence_ids) & supported)
        ) for item in option.assumptions
    }
    if decision_policy.enabled(board):
        result.update({
            ref: any(check.constraint_id == ref and check.result == "PASS"
                     for check in option.hard_constraint_results)
            for ref in decision_policy.constraints(board)
        })
    result.update(
        {
            item.id: (
                item.status in SUCCESSFULLY_CLOSED and item.option_version == option.version
                if board.deliberation else item.status == "resolved"
            )
            for item in board.objections
            if item.option_id == option_id
        }
    )
    return result


def valid_conditions(refs: list[str], status: dict[str, bool], required: bool) -> bool:
    return (
        (not required or bool(refs)) and len(set(refs)) == len(refs) and set(refs) <= status.keys()
    )


def validate_score(board: Blackboard, score: Scorecard, option_ids: list[str]) -> None:
    expected = set(option_ids)
    actual = [item.option_id for item in score.assessments]
    if set(actual) != expected or len(actual) != len(expected):
        raise ValueError(f"必须对本批候选各评分一次：{'、'.join(option_ids)}。")
    for item in score.assessments:
        status = condition_status(board, item.option_id)
        if not valid_conditions(
            item.condition_ids,
            status,
            item.stance == "conditional",
        ):
            allowed = "、".join(status) or "无"
            raise ValueError(
                f"{item.option_id} 的 condition_ids 缺失、重复或越界。"
                f"本方案有效编号：{allowed}。有条件支持须引用至少一个有效编号；"
                "若没有可引用条件且无法无条件支持，请用 abstain。"
            )


def option_assessments(board: Blackboard, option_id: str) -> list[Assessment]:
    version = next(item.version for item in board.options if item.id == option_id)
    return [
        item
        for role in ROLES
        if role in board.scores
        for item in board.scores[role].assessments
        if item.option_id == option_id and item.option_version == version
    ]


def consensus(board: Blackboard, option_id: str) -> float:
    status = condition_status(board, option_id)
    return sum(
        item.stance in {"support", "conditional"}
        and (item.stance == "support" or bool(item.condition_ids))
        and all(status.get(ref, False) for ref in item.condition_ids)
        for item in option_assessments(board, option_id)
    ) / len(ROLES)


def rankings(board: Blackboard, weights: dict[str, float]) -> list[dict]:
    results = []
    for option in shortlisted(board):
        assessments = option_assessments(board, option.id)
        complete = all(
            role in board.scores and sum(entry.option_id == option.id and entry.option_version == option.version
                                         for entry in board.scores[role].assessments) == 1
            for role in ROLES
        ) and all(
            None not in item.scores.model_dump().values() for item in assessments
        )
        values = []
        if complete:
            for item in assessments:
                scores = item.scores.model_dump()
                values.append(sum(weights[key] * scores[key] for key in weights))
        results.append(
            {
                "option_id": option.id,
                "title": option.title,
                "score": round(sum(values) / len(ROLES), 3) if values else None,
                "range": [round(min(values), 3), round(max(values), 3)] if values else None,
                "consensus": consensus(board, option.id),
            }
        )
    return sorted(
        results,
        key=lambda row: (-row["score"] if row["score"] is not None else 1, row["option_id"]),
    )


def sensitivity(board: Blackboard, weights: dict[str, float]) -> bool | None:
    ranked = [row for row in rankings(board, weights) if row["score"] is not None]
    if len(ranked) < 2:
        return None
    baseline = ranked[0]["option_id"]
    for key in weights:
        for delta in (-0.05, 0.05):
            perturbed = weights | {key: max(0, weights[key] + delta)}
            total = sum(perturbed.values())
            ranked = rankings(board, {name: weight / total for name, weight in perturbed.items()})
            if ranked[0]["option_id"] != baseline:
                return True
    return False


def blocking_ids(board: Blackboard, option_id: str) -> list[str]:
    option = next(item for item in board.options if item.id == option_id)
    if decision_policy.enabled(board):
        status = condition_status(board, option_id)
        return [
            *[item.id for item in option.assumptions if item.critical and not status[item.id]],
            *[issue.id for issue in board.objections if issue.option_id == option_id
              and (issue.blocking_level == "P0" or (issue.kind == "factual" and issue.severity == "major"))
              and (issue.status not in SUCCESSFULLY_CLOSED or issue.option_version != option.version)],
        ]
    return [
        item.id for item in option.assumptions if item.critical and item.status != "supported"
    ] + [
        issue.id
        for issue in board.objections
        if issue.option_id == option_id and issue.severity == "major" and (
            issue.status not in (SUCCESSFULLY_CLOSED if board.deliberation else {"resolved"})
            or issue.option_version != option.version
        )
    ]


def compose(board: Blackboard, option_id: str, weights: dict[str, float]) -> Proposal:
    option = next(item for item in board.options if item.id == option_id)
    decision = next(item for item in reversed(board.decisions) if item.kind == "select")
    related_issues = [item for item in board.objections if item.option_id == option_id]
    dependencies = {
        "option": option.model_dump(),
        "frame": board.frame.model_dump(),
        "objections": [item.model_dump() for item in related_issues],
        "decisions": [item.model_dump() for item in board.decisions],
        "rankings": rankings(board, weights),
        "weights": weights,
    }
    sections = {
        "背景与问题": board.idea,
        "目标用户": board.frame.audience,
        "价值主张": option.value,
        "范围与非目标": f"选定方向：{option.title}\n\n约束：{board.frame.constraints}\n\n边界：{option.limitations}",
        "核心功能": "\n".join(f"- {feature}" for feature in option.features),
        "技术方案概要": option.approach,
        "商业模式或资源方式": "课程原型。记录数据、开发和维护所需资源，商业假设待单独验证。",
        "成功指标": f"目标：{board.frame.goal}\n\n先采集当前做法的基线，再与原型任务结果对比。",
        "风险与关键假设": "\n".join(
            f"- {item.id} [{item.status}] {item.statement}。验证：{item.verification_plan}"
            for item in option.assumptions
        )
        or "当前候选未登记假设，仍需通过实际原型验证。",
        "里程碑": "1. 确认范围与验证标准\n2. 构建最小原型\n3. 验证主要假设并复核方向",
        "未决问题与分歧": "\n".join(
            f"- {item.id} [{item.status}] {item.reason}。下一步：{item.action}"
            for item in related_issues
            if item.status != "resolved"
        )
        or "当前选定方向暂无已登记的开放异议。",
        "决策依据": f"{decision.id} 选择 {option.id}。{decision.reason}\n\n"
        f"关联论点：{', '.join(option.claim_ids)}",
    }
    related_decisions = {item.decision_id for item in related_issues}
    tradeoffs = [item for item in board.decisions if item.id in related_decisions
                 and item.actor == "agent"]
    if tradeoffs:
        sections["讨论中的取舍"] = "\n".join(
            f"- {item.value['choice']}。依据：{item.reason}" for item in tradeoffs
        )
    return Proposal(option_id=option_id, sections=sections, dependency_hash=digest(dependencies))


def signoff_basis_ids(board: Blackboard, option: Option) -> set[str]:
    relevant = set(condition_status(board, option.id))
    relevant.update(ref for item in option.assumptions for ref in item.evidence_ids)
    relevant.update(ref for item in option.hard_constraint_results for ref in item.evidence_ids)
    relevant.update(item.evidence_id for item in board.objections
                    if item.option_id == option.id and item.evidence_id)
    if board.deliberation and board.deliberation.problem:
        relevant.update(item.id for item in core_goals(board))
    return relevant


def normalize_practical_signoff(board: Blackboard, reply: Signoff) -> None:
    """Keep stale objections in the record without treating them as new vetoes."""
    status = condition_status(board, board.proposal.option_id)
    reply.condition_ids = list(dict.fromkeys(ref for ref in reply.condition_ids if not status.get(ref)))
    if reply.verdict == "conditional" and not reply.condition_ids:
        reply.verdict = "accept_with_reservation"
    if reply.verdict == "block" and reply.basis_ids and all(status.get(ref) for ref in reply.basis_ids):
        option = next(item for item in board.options if item.id == board.proposal.option_id)
        # A title alone does not independently substantiate a new defect.
        quote = reply.design_quote
        if quote and quote != option.title and any(quote in text for text in decision_policy.design_text(option)):
            reply.basis_ids = []
        else:
            reply.verdict = "accept_with_reservation"
            reply.condition_ids = []
            reply.reason = ("拒签依据仅涉及已处理事项，保留原意见：" + reply.reason)[:2400]
    validate_signoff(board, reply)


def validate_signoff(board: Blackboard, reply: Signoff) -> None:
    status = condition_status(board, board.proposal.option_id)
    if not valid_conditions(reply.condition_ids, status, reply.verdict == "conditional"):
        raise ValueError("签署条件必须引用当前方案的约束、假设或异议。")
    if reply.verdict == "block":
        option = next(item for item in board.options if item.id == board.proposal.option_id)
        relevant = signoff_basis_ids(board, option)
        quote = reply.design_quote
        has_quote = quote and len(quote) >= 4 and any(quote in text for text in decision_policy.design_text(option))
        if (not reply.repair or (quote and not has_quote) or set(reply.basis_ids) - relevant
                or not (reply.basis_ids or has_quote)):
            raise ValueError(
                "硬性拒签须填写 repair，并引用 allowed_block_basis_ids 内的编号或摘录 "
                "allowed_design_quotes 中的原文。没有可核对依据的设计取舍请用 dissent。"
            )
        if reply.basis_ids and all(status.get(ref) for ref in reply.basis_ids):
            raise ValueError("拒签只引用了已经解决的条件。请依据当前证据重新签署。新缺陷可另行引用尚未解决的依据或设计原文。")


def signoffs_pass(board: Blackboard) -> bool:
    if not board.proposal:
        return False
    if decision_policy.enabled(board):
        from assignment1.convergence import signoff_blockers

        option = next(item for item in board.options if item.id == board.proposal.option_id)
        status = condition_status(board, option.id)
        return not signoff_blockers(board, option) and all(
            all(status.get(ref, False) or (board.deliberation.practical_review
                and ref in decision_policy.noncritical_fact_ids(board, option)) for ref in item.condition_ids)
            for item in board.signoffs.values()
        )
    status = condition_status(board, board.proposal.option_id)
    return set(board.signoffs) == set(ROLES) and all(
        item.verdict in {"approve", "conditional"}
        and (item.verdict == "approve" or bool(item.condition_ids))
        and all(status.get(ref, False) for ref in item.condition_ids)
        for item in board.signoffs.values()
    )


def scoring_rubric(weights: dict[str, float]) -> dict:
    return {name: {"label": DIMENSIONS[name], "weight": weight} for name, weight in weights.items()}

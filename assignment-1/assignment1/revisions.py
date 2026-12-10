from __future__ import annotations

from typing import Literal

from pydantic import Field

from assignment1 import decision_policy
from assignment1.chat import UNDECIDED
from assignment1.exploration import validate_option
from assignment1.options import core
from integration.models import ModelRunner
from integration.schemas import Blackboard, Decision, Frame, Option, OptionSeed, Record, Text

FeedbackScope = Literal["goal", "scope", "candidate", "technical", "wording"]
EDITABLE_DOCUMENT_SECTIONS = {"价值主张", "技术方案概要", "商业模式或资源方式", "里程碑", "修订与验证补充"}


class FeedbackImpact(Record):
    scope: FeedbackScope
    option_id: str | None = None
    replacement: Text | None = None
    reason: Text


class OptionUpdate(Record):
    option: OptionSeed
    reason: Text


class DocumentUpdate(Record):
    sections: dict[str, Text] = Field(min_length=1, max_length=5)


def validate_impact(board: Blackboard, feedback: str, review: FeedbackImpact) -> None:
    if review.scope in {"technical", "candidate"}:
        if review.option_id not in board.shortlist or review.replacement is not None:
            raise ValueError("局部修改必须指向仍参与比较的具体候选。")
    elif review.option_id is not None:
        raise ValueError("问题定义或文档修改不能同时指定候选。")
    if review.replacement is not None and (
        review.scope not in {"goal", "scope"} or review.replacement not in feedback
    ):
        raise ValueError("新目标或范围须引用用户退回意见中的原文。")


def assess_impact(board: Blackboard, decision: Decision, model: ModelRunner) -> FeedbackImpact:
    feedback = decision.value["feedback"].strip()
    scope = decision.value.get("feedback_scope")
    if scope and scope != "auto":
        option_id = None
        if scope in {"technical", "candidate"}:
            option_id = decision.value.get("option_id") or board.proposal.option_id
        impact = FeedbackImpact(
            scope=scope, option_id=option_id,
            replacement=feedback if scope in {"goal", "scope"} else None,
            reason="用户明确指定了修改范围。",
        )
    else:
        impact = model.run(
            "feedback_impact", "pm",
            {"feedback": feedback, "frame": board.frame.model_dump(),
             "selected_option": board.proposal.option_id,
             "options": [{"id": item.id, "title": item.title}
                         for item in board.options if item.id in board.shortlist]},
            FeedbackImpact, lambda review: validate_impact(board, feedback, review),
        )
    validate_impact(board, feedback, impact)
    decision.value["impact"] = impact.model_dump()
    return impact


def archive_problem(board: Blackboard, impact: FeedbackImpact) -> None:
    ledger = board.deliberation
    ledger.problem_history.append(ledger.problem)
    ledger.option_history.extend(
        item.model_copy(update={
            "status": "superseded" if item.status in {"active", "conditional", "selected"}
            else item.status,
            "elimination_reason": impact.reason if item.status in {"active", "conditional", "selected"}
            else item.elimination_reason,
        }, deep=True) for item in board.options
    )
    ledger.objection_history.extend(board.objections)
    for item in ledger.design_decisions:
        if item.status != "superseded":
            item.status = "superseded"
    ledger.generation += 1
    ledger.problem = None
    ledger.problem_round = ledger.supplement_round = 0
    ledger.problem_views.clear()
    ledger.problem_ambiguity.clear()
    ledger.problem_question = None
    ledger.exploration_dimensions.clear()
    ledger.semantic_history.extend(ledger.semantic_relations)
    ledger.semantic_relations.clear()
    ledger.divergence_quality = None
    ledger.last_supplement_ids.clear()
    ledger.negotiation_round = ledger.stalled_rounds = ledger.score_round = 0
    ledger.reserve_review_count = 0
    ledger.hard_claim_reviews.clear()
    ledger.round_progress = ""
    ledger.pending_revisions.clear()
    ledger.pending_revision_requests.clear()
    ledger.score_summaries.clear()
    ledger.dominated_by.clear()
    board.options.clear()
    board.shortlist.clear()
    board.objections.clear()
    board.critiques.clear()
    board.scores.clear()
    board.divergence_notes.clear()
    fields = board.frame.model_dump()
    key = "goal" if impact.scope == "goal" else "constraints"
    fields[key] = impact.replacement or UNDECIDED[key]
    board.frame = Frame.model_validate(fields)


def invalidate_proposal(board: Blackboard) -> None:
    decision_policy.archive_reviews(board)
    board.proposal = None
    board.proposal_review_issues.clear()
    ledger = board.deliberation
    ledger.trace = ledger.convergence = None
    board.outcome = board.stop_reason = None


def update_option(
    board: Blackboard, model: ModelRunner, option: Option, role, decision: Decision, impact: FeedbackImpact,
) -> OptionUpdate:
    relevant = [item for item in board.objections if item.option_id == option.id]
    evidence_ids = {item.evidence_id for item in relevant} | {
        ref for a in option.assumptions for ref in a.evidence_ids
    }

    def preserve_features(answer: OptionUpdate) -> OptionUpdate:
        if impact.scope != "technical":
            return answer
        return answer.model_copy(update={
            "option": answer.option.model_copy(update={"features": option.features.copy()}),
        })

    def check(answer: OptionUpdate) -> None:
        revised = preserve_features(answer).option
        if core(revised) == core(option):
            raise ValueError("局部设计修改需要实际机制或功能变化。")
        validate_option(board, revised)

    answer = model.run(
        "revise_feedback_option", role,
        {"scope": impact.scope, "feedback": decision.value["feedback"],
         "option": option.model_dump(), "problem": board.deliberation.problem.model_dump(),
         "dimensions": [item.model_dump() for item in board.deliberation.exploration_dimensions],
         "objections": [item.model_dump(exclude={"transitions"}) for item in relevant],
         "evidence": [item.model_dump() for item in board.evidence if item.id in evidence_ids]},
        OptionUpdate, check,
    )
    return preserve_features(answer)


def update_wording(board: Blackboard, model: ModelRunner, decision: Decision) -> None:
    proposal = board.proposal
    editable = {key: content for key, content in proposal.sections.items() if key in EDITABLE_DOCUMENT_SECTIONS}

    def check(answer: DocumentUpdate) -> None:
        if not answer.sections.keys() <= editable.keys() or all(
            text == editable[key] for key, text in answer.sections.items()
        ):
            raise ValueError("请仅更新可编辑章节中的措辞。")

    result = model.run(
        "revise_feedback_wording", "pm",
        {"sections": editable, "feedback": decision.value["feedback"], "revision": proposal.revision},
        DocumentUpdate, check,
    )
    decision_policy.archive_reviews(board)
    proposal.revision += 1
    proposal.sections.update(result.sections)

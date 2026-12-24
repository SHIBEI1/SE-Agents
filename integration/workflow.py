from __future__ import annotations

import operator
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, TypedDict, TypeVar

from assignment1 import (
    assumption_review,
    decision_policy,
    exploration,
    funnel,
    negotiation,
    phases,
    revisions,
    scope_contract,
    scope_repair,
    semantic,
    strategies,
    traceability,
    trade_study,
)
from assignment1 import deliberation as rules
from assignment1.argumentation import move_objection, option_ref, record_event
from assignment1.chat import UNDECIDED, frame_notes
from assignment1.convergence import (
    DeliberationController,
    assumption_pending,
    candidate_deliberation,
    constraint_pending,
    get_eligible_candidates,
    pending_options,
    progress,
    result,
    signoff_blockers,
    unfinished_ids,
    unresolved,
    update_candidates,
)
from assignment1.options import next_id
from assignment3.design_recheck import recheck
from assignment3.project import generate_files, recover_project, write_project
from assignment3.technical import build_report, context
from langgraph.graph import END, START, StateGraph
from langgraph.types import Overwrite, interrupt

from integration.human import validate_answer
from integration.models import ModelError, ModelInvalidOutput, ModelRunner
from integration.planning import (
    DesignSpecification,
    DevelopmentPlan,
    PlanEdit,
    PlanRepair,
    PlanReview,
    ScheduledTask,
    TaskProgress,
    edited_plan,
    export_plan,
    fingerprint,
    quality_metrics,
    refresh_ready,
    schedule,
    unique,
    validate_baseline,
    validate_plan,
    validate_unique_outputs,
)
from integration.reporting import export_design_spec, export_markdown
from integration.schemas import (
    ROLE_NAMES,
    ROLES,
    AssumptionReview,
    Blackboard,
    Critique,
    CritiqueBatch,
    Decision,
    DeliberationPause,
    DesignProbe,
    DesignQuestion,
    Divergence,
    DraftRevision,
    Evidence,
    Frame,
    Objection,
    ObjectionTransition,
    Option,
    ReviewBinding,
    Role,
    ScopeDraft,
    Scorecard,
    Signoff,
    TradeoffDecisions,
    digest,
)
from integration.storage import BudgetLimit, Store

T = TypeVar("T")


class GraphState(TypedDict, total=False):
    run_id: str
    revision: int
    tier: str
    branches: Annotated[list[str], operator.add]
    halt: bool
    revise: bool
    negotiated: bool
    evidence_submitted: bool
    plan_action: str
    exploration_step: str
    review_targets: list[str]
    feedback_route: str
    round_in_progress: bool
    negotiation_targets: list[str]
    negotiation_budget_stop: bool
    hard_repair: bool
    coverage_recheck: bool
    reopened_conditional: bool
    review_reserve: bool
    change: dict
    return_stage: str
    assumption_queue: list[dict]
    assumption_index: int
    recovering_spec: bool
    checking_facts: bool
    attest_pending: bool
    attest_confirmed: bool


class ProjectDecisionStopped(Exception):
    def __init__(self, answer: dict):
        self.answer = answer


def saved_critiques(store: Store, run_id: str, payload: dict) -> dict[Role, Critique]:
    legacy_hash = digest(payload)[:20]
    allowed_hashes = {
        role: {legacy_hash, digest(rules.critique_targets(payload, role))[:20]} for role in ROLES
    }
    saved = {}
    for task, raw in store.cached_phase(run_id, "critique"):
        _, role, input_hash, _ = task.split(":", 3)
        if role in saved or input_hash not in allowed_hashes.get(role, ()):
            continue
        try:
            review = Critique.model_validate_json(raw)
            rules.validate_critique(role, payload, review)
        except ValueError:
            continue
        saved[role] = review
    return saved


class Workshop:
    def __init__(self, store: Store, model: ModelRunner):
        self.store = store
        self.model = model

    def build(self, checkpointer):
        graph = StateGraph(GraphState)
        stages = {
            "reopen_entry": lambda state: {},
            "funnel_reopen": self.funnel_reopen,
            "funnel_assumption": self.funnel_assumption,
            "recover_requirements": self.recover_requirements,
            "requirements_spec": self.requirements_spec,
            "scope_validate": self.scope_validate,
            "requirements_confirm": self.requirements_confirm,
            "condition_attestation": self.condition_attestation,
            "engineering_design": self.engineering_design,
            "design_confirm": self.design_confirm,
            "task_decompose": self.task_decompose,
            "plan_review": self.plan_review,
            "plan_repair": self.plan_repair,
            "plan_confirm": self.plan_confirm,
            "orchestrate": self.orchestrate,
            "design_probe": self.design_probe,
            "design_clarify": self.design_clarify,
            "technical_report": self.technical_report,
            "project_probe": self.project_probe,
            "project_clarify": self.project_clarify,
            "project_build": self.project_build,
            "frame": self.frame,
            "single_direction": self.single_direction,
            "problem_explore": self.problem_explore,
            "problem_definition": self.problem_definition,
            "problem_gate": self.problem_gate,
            "cluster": self.cluster,
            "semantic_cluster": self.semantic_cluster,
            "synthesize": self.synthesize,
            "feasibility_gate": self.feasibility_gate,
            "divergence_gate": self.divergence_gate,
            "supplement_divergence": self.supplement_divergence,
            "shortlist": self.shortlist,
            "critique": self.critique,
            "resolve": self.resolve,
            "respond": self.respond,
            "revise_option": self.revise_option,
            "review_revision": self.review_revision,
            "convergence_check": self.convergence_check,
            "review_reserve": self.review_reserve,
            "score": self.score,
            "score_feedback": self.score_feedback,
            "select": self.select,
            "scope_refine": self.scope_refine,
            "decision_gate": self.decision_gate,
            "draft": self.draft,
            "signoff": self.signoff,
            "revise": self.revise,
            "proposal_confirm": self.proposal_confirm,
            "reopen_discussion": self.reopen_discussion,
        }
        for name, fn in stages.items():
            graph.add_node(name, fn)
        branches = [f"diverge_{role}" for role in ROLES]
        for role, branch in zip(ROLES, branches, strict=True):
            graph.add_node(branch, self.divergence_node(role))
        graph.add_conditional_edges(
            START,
            self.initial_stage,
            ["design_probe", "frame", "project_probe", "engineering_design", "design_confirm"],
        )
        graph.add_edge("design_probe", "design_clarify")
        graph.add_conditional_edges(
            "design_clarify",
            lambda state: END if state.get("halt") else "technical_report",
            [END, "technical_report"],
        )
        graph.add_conditional_edges(
            "technical_report",
            lambda state: "engineering_design" if self.flow_mode(state) == "full" and not state.get("halt") else END,
            ["engineering_design", END],
        )
        graph.add_conditional_edges(
            "requirements_spec",
            lambda state: "recover_requirements" if state.get("recovering_spec") else (
                END if state.get("halt") else "scope_validate" if self.model.config.uses_funnel else "requirements_confirm"
            ),
            [END, "recover_requirements", "requirements_confirm", "scope_validate"],
        )
        graph.add_conditional_edges(
            "scope_validate", lambda state: END if state.get("halt") else "requirements_confirm",
            [END, "requirements_confirm"],
        )
        graph.add_conditional_edges(
            "recover_requirements", lambda state: END if state.get("halt") else (
                "funnel_assumption" if state.get("assumption_queue") else "requirements_confirm"
            ),
            [END, "funnel_assumption", "requirements_confirm"],
        )
        graph.add_conditional_edges(
            "funnel_assumption", lambda state: END if state.get("halt") else (
                "funnel_assumption" if state.get("assumption_queue") else
                "review_revision" if state.get("checking_facts") else "requirements_confirm"
            ),
            [END, "funnel_assumption", "review_revision", "requirements_confirm"],
        )
        graph.add_conditional_edges(
            "requirements_confirm",
            lambda state: "condition_attestation" if state.get("attest_pending") else (
                END if state.get("halt") else (
                    "funnel_assumption" if state.get("assumption_queue") else
                    "requirements_spec" if state.get("revise") else
                    "design_confirm" if state.get("plan_action") in {"confirm_requirements", "confirm_design"} else
                    "engineering_design" if self.model.config.evaluation_only else "technical_report"
                )
            ),
            [END, "funnel_assumption", "requirements_spec", "design_confirm", "engineering_design",
             "technical_report", "condition_attestation"],
        )
        graph.add_conditional_edges(
            "condition_attestation",
            lambda state: END if state.get("halt") else "review_revision",
            [END, "review_revision"],
        )
        graph.add_conditional_edges(
            "engineering_design", lambda state: END if state.get("halt") else "design_confirm",
            [END, "design_confirm"],
        )
        graph.add_conditional_edges(
            "design_confirm",
            lambda state: END if state.get("halt") else (
                "engineering_design" if state.get("revise") else
                "plan_confirm" if state.get("plan_action") in {"confirm_requirements", "confirm_design"} else "task_decompose"
            ),
            [END, "engineering_design", "plan_confirm", "task_decompose"],
        )
        graph.add_conditional_edges(
            "task_decompose", lambda state: END if state.get("halt") else "plan_review",
            [END, "plan_review"],
        )
        graph.add_conditional_edges(
            "plan_review",
            lambda state: END if state.get("halt") else (
                "task_decompose" if state.get("revise") else {
                    "repair": "plan_repair", "repair_followup": "plan_repair",
                    "confirm_requirements": "requirements_confirm",
                    "confirm_design": "design_confirm", "approved": "orchestrate",
                }.get(state.get("plan_action"), "plan_confirm")
            ),
            [END, "task_decompose", "plan_confirm", "plan_repair", "requirements_confirm",
             "design_confirm", "orchestrate"],
        )
        graph.add_conditional_edges(
            "plan_repair",
            lambda state: "plan_review" if state.get("plan_action") == "repaired" else "plan_confirm",
            ["plan_review", "plan_confirm"],
        )
        graph.add_conditional_edges(
            "plan_confirm",
            lambda state: END if state.get("halt") else (
                "task_decompose" if state.get("revise") else {
                    "saved": "plan_confirm", "review": "plan_review", "recheck": "plan_review",
                    "repair": "plan_repair",
                }.get(state.get("plan_action"), "orchestrate")
            ),
            [END, "task_decompose", "orchestrate", "plan_confirm", "plan_review", "plan_repair"],
        )
        graph.add_edge("orchestrate", END)
        graph.add_edge("reopen_entry", "funnel_reopen")
        graph.add_conditional_edges(
            "funnel_reopen", lambda state: state["return_stage"],
            [END, "proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm",
             "decision_gate"],
        )
        graph.add_edge("project_probe", "project_clarify")
        graph.add_conditional_edges(
            "project_clarify",
            lambda state: END if state.get("halt") else "project_build",
            [END, "project_build"],
        )
        graph.add_edge("project_build", END)
        graph.add_conditional_edges(
            "frame",
            lambda state: END if state.get("halt") else (
                "problem_definition" if state.get("tier") in {"direct", "modular"} else
                "problem_explore" if self.exploration_enabled(state) else branches
            ),
            [END, "problem_definition", "problem_explore", *branches],
        )
        graph.add_edge("problem_explore", "problem_definition")
        graph.add_edge("problem_definition", "problem_gate")
        graph.add_conditional_edges(
            "problem_gate",
            lambda state: END if state.get("halt") else (
                "problem_explore" if state.get("revise") else (
                    "single_direction" if state.get("tier") == "direct" else branches
                )
            ),
            [END, "problem_explore", "single_direction", *branches],
        )
        graph.add_edge("single_direction", "feasibility_gate")
        graph.add_edge(branches, "cluster")
        graph.add_conditional_edges(
            "cluster",
            lambda state: END if state.get("halt") else (
                "semantic_cluster" if self.exploration_enabled(state) else
                "synthesize" if self.has_deliberation(state) else "shortlist"
            ),
            [END, "semantic_cluster", "synthesize", "shortlist"],
        )
        graph.add_conditional_edges(
            "semantic_cluster",
            lambda state: "feasibility_gate" if self.model.config.uses_funnel or state.get("exploration_step") else "synthesize",
            ["synthesize", "feasibility_gate"],
        )
        graph.add_conditional_edges(
            "synthesize",
            lambda state: "semantic_cluster" if state.get("exploration_step") == "synthesis"
            else "feasibility_gate",
            ["semantic_cluster", "feasibility_gate"],
        )
        graph.add_conditional_edges(
            "feasibility_gate",
            lambda state: END if state.get("halt") else "score" if state.get("negotiated") else (
                "shortlist" if state.get("tier") in {"direct", "modular"} else
                "divergence_gate" if self.exploration_enabled(state) else "shortlist"
            ),
            [END, "shortlist", "score", "divergence_gate"],
        )
        graph.add_conditional_edges(
            "divergence_gate",
            lambda state: END if state.get("halt") else (
                "supplement_divergence" if state.get("revise") else "shortlist"
            ),
            [END, "supplement_divergence", "shortlist"],
        )
        graph.add_edge("supplement_divergence", "semantic_cluster")
        graph.add_conditional_edges(
            "critique",
            lambda state: "respond" if self.has_deliberation(state) else "resolve",
            ["respond", "resolve"],
        )
        graph.add_conditional_edges(
            "respond", lambda state: END if state.get("halt") else "revise_option",
            [END, "revise_option"],
        )
        graph.add_edge("revise_option", "review_revision")
        graph.add_edge("review_revision", "convergence_check")
        graph.add_conditional_edges(
            "convergence_check",
            lambda state: END if state.get("halt") else (
                "review_reserve" if state.get("review_reserve")
                else "respond" if state.get("revise") else "feasibility_gate"
            ),
            [END, "review_reserve", "respond", "feasibility_gate"],
        )
        graph.add_edge("review_reserve", "critique")
        graph.add_conditional_edges(
            "select",
            lambda state: END if state.get("halt") else (
                "scope_refine" if self.model.config.uses_funnel else
                "decision_gate" if self.has_deliberation(state) else "draft"
            ),
            [END, "scope_refine", "decision_gate", "draft"],
        )
        graph.add_conditional_edges(
            "score", self.after_scoring, [END, "score_feedback", "select", "decision_gate"],
        )
        graph.add_conditional_edges(
            "score_feedback", self.after_scoring, [END, "score_feedback", "select", "decision_gate"],
        )
        graph.add_conditional_edges(
            "shortlist", lambda state: END if state.get("halt") else (
                "score" if state.get("tier") in {"direct", "modular"} else "critique"
            ), [END, "score", "critique"],
        )
        for start, destination in (
            ("resolve", "score"),
            ("scope_refine", "decision_gate"),
            ("decision_gate", "draft"),
            ("draft", "signoff"),
        ):
            graph.add_conditional_edges(
                start,
                lambda state, next_node=destination: END if state.get("halt") else next_node,
                [END, destination],
            )
        graph.add_conditional_edges(
            "signoff",
            self.after_signoff,
            ["revise", "respond", "proposal_confirm", "requirements_spec", END],
        )
        graph.add_edge("revise", "signoff")
        graph.add_conditional_edges(
            "proposal_confirm",
            lambda state: END if state.get("halt") else (
                "funnel_assumption" if state.get("assumption_queue") else
                "review_revision" if state.get("evidence_submitted") else
                "reopen_discussion" if state.get("revise") else "requirements_spec"
            ),
            [END, "funnel_assumption", "review_revision", "reopen_discussion", "requirements_spec"],
        )
        graph.add_conditional_edges(
            "reopen_discussion", lambda state: state.get("feedback_route", "frame"),
            ["frame", "critique", "signoff"],
        )
        return graph.compile(checkpointer=checkpointer)

    def initial_stage(self, state: GraphState) -> str:
        board = self.store.board(state["run_id"], state["revision"])
        if board.project_build:
            return "project_probe"
        if self.flow_mode(state) == "planning":
            return "design_confirm" if board.engineering.design else "engineering_design"
        if self.flow_mode(state) == "full":
            return "frame"
        return "design_probe" if self.model.config.technical_mode else "frame"

    def flow_mode(self, state: GraphState) -> str:
        engineering = self.store.board(state["run_id"], state["revision"]).engineering
        if engineering is None:
            return "legacy"
        return "planning" if engineering.source_text else "full"

    def has_deliberation(self, state: GraphState) -> bool:
        return self.store.board(state["run_id"], state["revision"]).deliberation is not None

    def exploration_enabled(self, state: GraphState) -> bool:
        return self.model.config.deliberation_mode == "complete" and self.has_deliberation(state)

    def after_signoff(self, state: GraphState) -> str:
        if state.get("halt"):
            return END
        if state.get("hard_repair"):
            return "respond"
        if state.get("revise"):
            return "revise"
        if self.model.config.internal_deliberation:
            return "proposal_confirm"
        board = self.store.board(state["run_id"], state["revision"])
        if self.flow_mode(state) == "full" and board.outcome == "completed":
            return "requirements_spec"
        return END

    def after_scoring(self, state: GraphState) -> str:
        if state.get("halt"):
            return END
        if state.get("checking_facts"):
            return "decision_gate"
        if self.exploration_enabled(state) and state.get("tier") not in {"direct", "modular"}:
            board = self.store.board(state["run_id"], state["revision"])
            if not state.get("negotiation_budget_stop") and trade_study.targets(
                board, self.model.config.max_score_rounds,
            ):
                return "score_feedback"
        return "select"

    def proposal_confirm(self, state: GraphState) -> GraphState:
        board = self.load(state, "proposal_confirm")
        snapshot = digest(board.proposal.model_dump())
        targets = {
            item.id: item.reason for item in board.objections if board.deliberation
            and item.option_id == board.proposal.option_id and item.kind == "factual"
            and item.status == "awaiting_evidence"
        }
        blockers = []
        if board.deliberation:
            option = next(item for item in board.options if item.id == board.proposal.option_id)
            blockers = signoff_blockers(board, option)
            verdict = board.deliberation.convergence
            if decision_policy.enabled(board) and verdict.status not in {"CONVERGED", "ADJUDICATED", "CONDITIONAL"}:
                blockers = blockers or [verdict.reason]
        facts = assumption_review.facts(board)
        if state.get("reopened_conditional") and facts:
            return self.start_assumption_review(state, board, "proposal_confirm", facts)
        if funnel.state(board) and not facts and not blockers and not board.proposal_review_issues:
            answer = self.automatic({"approve": True, "snapshot": snapshot}, "已冻结范围且通过多角色签署")
        else:
            answer = self.ask(state, "proposal_confirm", snapshot[:12], {
                "snapshot": snapshot,
                "needs_risk_ack": bool(board.proposal_review_issues) and not blockers,
                "approval_blocked": bool(blockers),
                "approval_blocking_reasons": blockers,
                "scope_frozen": bool(funnel.state(board)),
                "evidence_targets": targets, "review_count": len(facts),
                "deferred_confirmations": (
                    list(board.deliberation.deferred_confirmations) if board.deliberation else []
                ),
                "feedback_options": {
                    item.id: item.title for item in board.options if item.id in board.shortlist
                } if board.deliberation and board.deliberation.problem else {},
            })
        if answer["value"] == {"stop": True}:
            return self.user_stop(state, "proposal_confirm", board, answer)
        if answer["value"].get("action") == "review_assumptions":
            return self.start_assumption_review(state, board, "proposal_confirm", facts)
        if state.get("reopened_conditional"):
            board.outcome = board.stop_reason = None
            board.engineering.requirements_approval = None
        if answer["value"].get("action") == "provide_evidence":
            option_id = board.proposal.option_id
            self.register_proposal_evidence(board, answer)
            return self.commit(
                state, "proposal_confirm", board, evidence_submitted=True, negotiation_budget_stop=False,
                reopened_conditional=False,
                review_targets=[option_id] if board.deliberation.problem else [],
            )
        approval = self.log_decision(board, "proposal_confirm", answer)
        if board.deliberation and answer["value"]["approve"]:
            for item in board.deliberation.design_decisions:
                if item.status == "proposed" and item.selected_option == board.proposal.option_id:
                    item.status, item.approved_by = "approved", approval.id
            if board.deliberation.convergence.status in {"CONVERGED", "ADJUDICATED"}:
                option = next(item for item in board.options if item.id == board.proposal.option_id)
                option.status = "selected"
        return self.commit(
            state, "proposal_confirm", board, revise=not answer["value"]["approve"],
            evidence_submitted=False, reopened_conditional=False,
        )

    def register_proposal_evidence(self, board: Blackboard, answer: dict) -> None:
        value = answer["value"]
        ids = set(value.get("issue_ids", [value.get("issue_id")]))
        option = next(item for item in board.options if item.id == board.proposal.option_id)
        targets = [item for item in board.objections if item.id in ids]
        if len(targets) != len(ids) or any(
            issue.option_id != option.id or issue.option_version != option.version for issue in targets
        ):
            raise ValueError("只能为当前候选版本提交证据。")
        board.deliberation.round_progress = progress(board)
        evidence = Evidence(
            id=next_id(board, "EVD", len(board.evidence) + 1), source=value["source"],
            excerpt=value["excerpt"], judgment=value["verdict"],
        )
        board.evidence.append(evidence)
        for issue in targets:
            issue.evidence_id = evidence.id
            issue.decision_id = self.log_decision(board, "resolve", {
                **answer, "value": {**value, "issue_id": issue.id,
                                     "option_id": option.id, "option_version": option.version},
            }).id
        assumptions = {item.assumption_id for item in targets if item.assumption_id}
        for assumption in option.assumptions:
            if assumption.id in assumptions:
                assumption.evidence_ids.append(evidence.id)
                assumption.status = (
                    evidence.judgment if evidence.judgment != "supported" else "unverified"
                )
        for linked in board.objections:
            if (linked.assumption_id in assumptions and linked.option_id == option.id
                    and linked.option_version == option.version):
                linked.evidence_id = evidence.id
        record_event(
            board, option, author=answer["actor"], kind="EVIDENCE", relation="derives_from",
            targets=[*(item.id for item in targets), option_ref(option)], content=evidence.excerpt,
            rationale=answer["reason"], evidence_ids=[evidence.id],
        )
        option.hard_constraint_results.clear()
        decision_policy.archive_reviews(board)
        if decision_policy.enabled(board):
            board.proposal = None

    def funnel_reopen(self, state: GraphState) -> GraphState:
        board = self.load(state, "funnel_reopen")
        change = funnel.change_request(board, state["change"], self.model.config.max_reopens)
        answer = self.ask(state, "funnel_reopen", digest(change)[:12], change)
        if answer["value"] == {"stop": True}:
            return {**self.user_stop(state, "funnel_reopen", board, answer), "return_stage": END}
        if answer["actor"] != "human":
            raise ValueError("变更需要人工批准")
        record = self.log_decision(board, "funnel_reopen", answer)
        funnel.apply_change(board, change, record)
        if not record.value["approve"]:
            return self.commit(state, "funnel_reopen", board, change={})
        ledger = board.deliberation
        if change["target"] == "direction":
            selection = self.log_decision(board, "select", {
                **answer, "value": {"option_id": ledger.frozen_option, "option_version": ledger.frozen_version,
                                    "change_ref": record.id},
            })
            ledger.funnel_state.decision_refs.append(selection.id)
            funnel.seal(board)
        decision_policy.archive_reviews(board)
        for adr in ledger.design_decisions:
            adr.status = "superseded"
        ledger.trace = board.technical_report = board.proposal = None
        board.outcome = board.stop_reason = None
        board.engineering = type(board.engineering)(max_parallel=board.engineering.max_parallel)
        return self.commit(state, "funnel_reopen", board, change={}, return_stage="decision_gate",
                           plan_action="", halt=False, revise=False, evidence_submitted=False,
                           review_targets=[], reopened_conditional=False)

    def reopen_discussion(self, state: GraphState) -> GraphState:
        board = self.load(state, "reopen_discussion")
        if funnel.state(board):
            raise ValueError("已冻结方案只允许通过人工变更入口调整")
        decision = board.decisions[-1]
        board.engineering.feedback.append(decision.value["feedback"])
        if board.deliberation and board.deliberation.problem:
            impact = revisions.assess_impact(board, decision, self.model)
            if impact.scope == "wording":
                revisions.update_wording(board, self.model, decision)
                return self.commit(
                    state, "reopen_discussion", board, feedback_route="signoff",
                    revise=False, halt=False, review_targets=[],
                )
            if impact.scope in {"candidate", "technical"}:
                option = next(item for item in board.options if item.id == impact.option_id)
                role = negotiation.author(board, option)
                update = revisions.update_option(board, self.model, option, role, decision, impact)
                negotiation.apply_revision(board, option, update.option, update.reason, [decision.id])
                revisions.invalidate_proposal(board)
                board.deliberation.negotiation_round = board.deliberation.stalled_rounds = 0
                board.deliberation.reserve_review_count = 0
                board.deliberation.candidate_deliberation.pop(option.id, None)
                return self.commit(
                    state, "reopen_discussion", board, feedback_route="critique",
                    revise=False, halt=False, review_targets=[option.id], negotiation_budget_stop=False,
                )
            revisions.archive_problem(board, impact)
            board.deliberation.candidate_deliberation.clear()
            revisions.invalidate_proposal(board)
            return self.commit(
                state, "reopen_discussion", board, branches=Overwrite([]), revise=False,
                negotiated=False, feedback_route="frame", exploration_step="", review_targets=[],
            )
        if board.deliberation:
            ledger = board.deliberation
            ledger.generation += 1
            ledger.option_history.clear()
            ledger.events.clear()
            ledger.pending_revisions.clear()
            ledger.pending_revision_requests.clear()
            ledger.trace, ledger.convergence = None, None
            ledger.negotiation_round, ledger.stalled_rounds = 0, 0
            ledger.round_progress = ""
            ledger.candidate_deliberation.clear()
            ledger.problem = None
            ledger.problem_round = ledger.supplement_round = 0
            ledger.problem_views.clear()
            ledger.problem_ambiguity.clear()
            ledger.problem_question = None
            ledger.exploration_dimensions.clear()
            ledger.semantic_relations.clear()
            ledger.divergence_quality = None
            ledger.last_supplement_ids.clear()
            ledger.score_round = 0
            ledger.score_summaries.clear()
            ledger.dominated_by.clear()
            for item in ledger.design_decisions:
                item.status = "superseded"
        board.divergence_notes.clear()
        board.claims.clear()
        board.options.clear()
        board.shortlist.clear()
        board.critiques.clear()
        board.objections.clear()
        board.evidence.clear()
        board.scores.clear()
        board.signoffs.clear()
        board.proposal = None
        board.review_snapshot_hash = None
        board.proposal_review_issues.clear()
        board.outcome = board.stop_reason = None
        return self.commit(
            state, "reopen_discussion", board, branches=Overwrite([]), revise=False, negotiated=False,
            exploration_step="", feedback_route="frame", review_targets=[],
        )

    def recover_requirements(self, state):
        board = self.load(state, "recover_requirements")
        try:
            assumption_review.restore_draft(board, self.model.config)
        except ValueError as exc:
            return {**self.scope_stop(state, board, "requirements_spec", exc), "recovering_spec": False}
        funnel.state(board).issues.clear()
        funnel.state(board).spec_status = "FROZEN_WITH_NOTES"
        return self.start_assumption_review(state, board, "recover_requirements",
                                            assumption_review.draft_items(board))

    def start_assumption_review(self, state, board, phase, items):
        board.outcome = board.stop_reason = None
        board.engineering.requirements_approval = None
        return self.commit(state, phase, board, assumption_queue=items, assumption_index=0,
                           recovering_spec=False, reopened_conditional=False, halt=False, revise=False)

    def funnel_assumption(self, state):
        board = self.load(state, "funnel_assumption")
        queue, index = state["assumption_queue"], state["assumption_index"]
        item = queue[index]
        payload = assumption_review.payload(board, item, index + 1, len(queue))
        answer = self.ask(state, "funnel_assumption", item["ref"], payload)
        if answer["value"] == {"stop": True}:
            return self.user_stop(state, "funnel_assumption", board, answer)
        record = self.log_decision(board, "funnel_assumption", answer)
        assumption_review.apply(board, item, record)
        if index + 1 < len(queue):
            return self.commit(state, "funnel_assumption", board, assumption_index=index + 1)
        if payload["needs_evidence"]:
            decision_policy.archive_reviews(board)
            for adr in board.deliberation.design_decisions:
                adr.status = "superseded"
            board.deliberation.trace = board.proposal = board.technical_report = None
            board.engineering = type(board.engineering)(max_parallel=board.engineering.max_parallel)
            return self.commit(state, "funnel_assumption", board, assumption_queue=[], checking_facts=True,
                               review_targets=[payload["option_id"]], negotiation_budget_stop=False,
                               round_in_progress=False, hard_repair=False)
        return self.commit(state, "funnel_assumption", board, assumption_queue=[], checking_facts=False)

    def scope_stop(self, state, board, phase, error):
        board.outcome = "partial"
        f = funnel.state(board)
        if phase == "requirements_spec":
            f.spec_status = "BLOCKED"
        elif phase == "engineering_design":
            board.engineering.design_approval = None
        funnel.record_issue(board, phase, "INVALID_ARTIFACT", str(error))
        board.stop_reason = f"冻结范围校验未通过，已保留当前草稿。{error}"[:2300]
        return self.commit(state, phase, board, halt=True)

    def requirements_spec(self, state: GraphState) -> GraphState:
        board = self.load(state, "requirements_spec")
        board.outcome = None
        engineering = board.engineering
        context = traceability.specification_context(board)
        f = funnel.state(board)
        if f:
            f.spec_status = "VALIDATING"
            f.issues.clear()
        spec = self.model.run(
            "requirements_spec", "user",
            funnel.scoped_input(board, context) if f else {"想法": board.idea, "选定方案": traceability.proposal_for_specification(board, context),
             "尚未解决的评审条件": board.proposal_review_issues,
             **board.design_reference_context(),
             "修改意见": engineering.feedback, **context,
             **({"对照实验": True} if self.model.config.evaluation_only else {})},
            scope_repair.Draft if f else DesignSpecification,
            None if f else lambda draft: scope_contract.validate_content(board, draft),
        )
        if f:
            f.pending_draft = spec.model_dump()
            engineering.requirements = engineering.requirements_approval = None
            engineering.design = engineering.design_approval = None
            engineering.plan = engineering.plan_approval = engineering.plan_review = None
            board.technical_report = board.deliberation.trace = None
            return self.commit(state, "requirements_spec", board, halt=False, revise=False)
        return self.freeze_spec(state, board, spec)

    def scope_validate(self, state):
        board = self.load(state, "scope_validate")
        f = funnel.state(board)
        spec = scope_repair.complete(self.model, board, scope_repair.Draft.model_validate(f.pending_draft))
        if spec is None:
            reason = "；".join(f"{i.feature_id or i.field_path} {i.description}" for i in f.issues if i.blocking)
            return self.scope_stop(state, board, "requirements_spec", reason or "验收缺口或必要模块无法补全")
        board.engineering.requirements = spec
        f.pending_draft = None
        try:
            funnel.validate_spec(board, spec, final=False)
        except ValueError as exc:
            return self.scope_stop(state, board, "requirements_spec", exc)
        return self.freeze_spec(state, board, spec)

    def freeze_spec(self, state, board, spec):
        engineering = board.engineering
        f = funnel.state(board)
        if board.deliberation:
            spec = traceability.retain_uncertainties(board, spec)
            if funnel.state(board):
                try:
                    funnel.validate_spec(board, spec)
                except ValueError as exc:
                    return self.scope_stop(state, board, "requirements_spec", exc)
            trace = traceability.frozen_links(board, spec) or self.model.run(
                "requirement_trace", "user",
                {"requirements": [item.model_dump() for item in spec.requirements],
                 "user_sources": traceability.user_sources(board),
                 "design_decisions": [item.model_dump() for item in traceability.approved_decisions(board)]},
                traceability.RequirementSources,
                lambda reply: traceability.validate_trace(board, spec, reply),
            )
            traceability.save_trace(board, spec, trace)
        engineering.requirements = spec
        engineering.requirements_approval = None
        if f:
            for issue in f.issues:
                if issue.severity == "scope":
                    issue.blocking = False
            if (spec.assumptions or any(r.verification_gaps for r in spec.requirements)
                    or spec.decision_context.verification_conditions):
                funnel.record_issue(board, "requirements_spec", "OPEN_QUESTIONS", "假设与验证缺口见规格",
                                    severity="note", action="retain")
            f.spec_status = "FROZEN_WITH_NOTES" if any(i.severity == "note" for i in f.issues) else "FROZEN"
        return self.commit(state, "requirements_spec", board, halt=False, revise=False)

    def confirm_engineering(self, state: GraphState, kind: str, document) -> GraphState:
        board = self.load(state, kind)
        engineering = board.engineering
        expected = fingerprint(document)
        risk = kind == "design_confirm" and engineering.design_review_pending
        items = []
        if kind == "design_confirm" and funnel.state(board):
            funnel.validate_spec(board, document)
            validate_baseline(engineering.requirements, document)
            scope_repair.validate_outputs(board)
        if kind == "requirements_confirm" and funnel.state(board):
            funnel.validate_spec(board, document)
            traceability.verify_baseline_trace(board)
            if not state.get("plan_action"):
                items = assumption_review.facts(board) or assumption_review.draft_items(board)
            require_review = bool(items or document.decision_context.execution_status == "conditional"
                        or any(d.kind == "funnel_assumption" for d in board.decisions))
        else:
            require_review = risk
        explicit = kind == "requirements_confirm" and (
            state.get("tier") in {"direct", "modular"} or self.model.config.deliberation_tier == "deliberate"
        )
        explicit = self.model.config.explicit_spec_approval or explicit or (kind == "design_confirm" and self.model.config.stop_after_design)
        if funnel.state(board) and not require_review and not state.get("plan_action") and not explicit:
            answer = self.automatic({"approve": True, "snapshot": expected}, "冻结范围校验通过")
        else:
            answer = self.ask(state, kind, expected[:12], {
                "snapshot": expected, "document": document.model_dump(),
                "needs_risk_ack": risk,
                "approval_blocked": False, "review_count": len(items),
            })
        if answer["value"] == {"stop": True}:
            return self.user_stop(state, kind, board, answer)
        if answer["value"].get("action") == "review_assumptions":
            return self.start_assumption_review(state, board, kind, items)
        self.log_decision(board, kind, answer)
        approved = answer["value"]["approve"]
        field = {"requirements_confirm": "requirements_approval",
                 "design_confirm": "design_approval"}[kind]
        setattr(engineering, field, expected if approved else None)
        if not approved:
            engineering.feedback.append(answer["value"]["feedback"])
            if state.get("plan_action") in {"confirm_requirements", "confirm_design"}:
                engineering.design_approval = engineering.plan_approval = None
                engineering.plan = engineering.plan_review = None
                engineering.plan_repair_snapshot = None
                engineering.plan_repair_feedback = ""
                engineering.plan_revisions = 0
                engineering.schedule_rows = []
        if approved and kind == "design_confirm" and self.model.config.stop_after_design:
            traceability.verify_delivery(board)
            board.outcome = "completed"
            board.stop_reason = "设计规格已确认，作业一已完成。可下载规格并导入作业二。"
            return self.commit(state, kind, board, halt=True, revise=False)
        if (approved and kind == "requirements_confirm" and document.decision_context
                and document.decision_context.execution_status == "conditional"):
            conditions = scope_contract.unresolved_conditions(board)
            if funnel.state(board):
                option = assumption_review.selected(board)
                blocked = (assumption_review.facts(board) or constraint_pending(board, option)
                           or any(issue.blocking_level == "P0" for issue in unresolved(board, option)))
                if not blocked:
                    return self.commit(state, kind, board, halt=False, revise=False)
            if self.model.config.uses_condition_attestation and conditions and not state.get("attest_confirmed"):
                # 人工书面确认节点：门禁不放宽，仍要求 supported 证据；这里停下请人把
                # 待验证条件的合法依据写进来，而不是把条件性规格裸停在 partial。
                board.outcome = board.stop_reason = None
                return self.commit(state, kind, board, halt=False, revise=False, attest_pending=True)
            board.outcome = "partial"
            board.stop_reason = "已确认产品方向和条件性规格。完成待验证条件后方可进入实施。"
            return self.commit(state, kind, board, halt=True, revise=False)
        return self.commit(state, kind, board, halt=False, revise=not approved)

    def requirements_confirm(self, state: GraphState) -> GraphState:
        board = self.store.board(state["run_id"], state["revision"])
        return self.confirm_engineering(state, "requirements_confirm", board.engineering.requirements)

    def condition_attestation(self, state: GraphState) -> GraphState:
        """人工书面确认待验证条件：把人补成门禁所需的证据提供方，再重新评估收敛。

        门禁本身完全不放宽——仍要求 supported 证据与 supported 状态。这里只提供一条
        合法通道：请人逐条就待验证的数据来源/授权写出可核对依据，登记为 Evidence，
        绑定到对应异议/假设/硬约束，然后照常重新计算收敛与产品可执行状态。若人工
        结论不足以解除全部条件，则维持 partial 并列出剩余条件，绝不强行放行。
        """
        board = self.load(state, "condition_attestation")
        document = board.engineering.requirements
        snapshot = fingerprint(document)
        conditions = scope_contract.unresolved_conditions(board)
        payload = {
            "snapshot": snapshot,
            "conditions": conditions,
            "idea": board.idea,
        }
        answer = self.ask(state, "condition_attest", snapshot[:12], payload)
        if answer["value"] == {"stop": True}:
            return self.user_stop(state, "condition_attestation", board, answer)

        # 书面确认必须由真人（或演示模式下的演示决策者）给出；agent 不能自证。
        if answer.get("actor") not in {"human", "demo"}:
            raise ValueError("待验证条件必须由人工书面确认，代理不得代替签署。")

        record = self.log_decision(board, "condition_attest", answer)
        option = next(item for item in board.options if item.id == board.proposal.option_id)
        assumptions = {item.id: item for item in option.assumptions}
        objections = {item.id: item for item in board.objections}

        # 逐条登记人工证据，绑定语义与 provide_evidence / assumption_review.apply 完全一致。
        # 关闭事实异议、判定硬约束仍由之后的独立复核决定——门禁绝不被人工直接改写。
        for item in answer["value"]["conditions"]:
            ref = item["ref"]
            evidence = Evidence(
                id=next_id(board, "EVD", len(board.evidence) + 1),
                source=item["source"], excerpt=item["excerpt"], judgment=item["verdict"],
            )
            board.evidence.append(evidence)
            bound = False
            if ref in objections:
                issue = objections[ref]
                issue.evidence_id = evidence.id
                issue.decision_id = record.id
                assumption = assumptions.get(issue.assumption_id) if issue.assumption_id else None
                if assumption and evidence.id not in assumption.evidence_ids:
                    assumption.evidence_ids.append(evidence.id)
                bound = True
            if ref in assumptions:
                assumption = assumptions[ref]
                if evidence.id not in assumption.evidence_ids:
                    assumption.evidence_ids.append(evidence.id)
                assumption.status = (
                    evidence.judgment if evidence.judgment == "supported" else "refuted"
                )
                bound = True
            if ref in conditions and ref in decision_policy.constraints(board):
                evidence.constraint_id = ref
                evidence.option_id = option.id
                evidence.option_version = option.version
                bound = True
            if not bound:
                raise ValueError(f"确认项 {ref} 不属于当前待验证条件。")
            record_event(
                board, option, author=answer["actor"], kind="EVIDENCE", relation="derives_from",
                targets=[option_ref(option)], content=evidence.excerpt, rationale=answer["reason"],
                evidence_ids=[evidence.id],
            )

        # 与 register_proposal_evidence 一致：清空硬约束结论，交给 feasibility_gate 基于新证据重判。
        option.hard_constraint_results.clear()
        decision_policy.archive_reviews(board)
        # 走 provide_evidence 之后那条已被验证的复核链路：独立评审基于人工书面证据重新
        # 核对事实异议/硬约束，重新评估收敛，再生成状态为 ready 的规格。门禁不放宽。
        return self.commit(
            state, "condition_attestation", board, halt=False, revise=False,
            attest_confirmed=True, attest_pending=False, evidence_submitted=True, checking_facts=True,
            negotiation_budget_stop=False,
            review_targets=[option.id] if board.deliberation.problem else [],
        )

    def engineering_design(self, state: GraphState) -> GraphState:
        board = self.load(state, "engineering_design")
        engineering = board.engineering
        baseline = engineering.requirements
        if board.deliberation:
            if not funnel.state(board) and baseline and baseline.decision_context and baseline.decision_context.execution_status == "conditional":
                raise ValueError("条件性需求规格尚不可进入实施设计。")
            if engineering.requirements_approval != fingerprint(baseline):
                raise ValueError("当前需求尚未确认。")
            traceability.verify_baseline_trace(board)

        def check(spec):
            scope_contract.validate_content(board, spec)
            if baseline and spec.requirements != baseline.requirements:
                raise ValueError("设计规格必须保留已确认需求，不能改写需求基线。")
            if board.deliberation:
                traceability.validate_ruling_links(board, spec, board.deliberation.trace.links)

        draft = self.model.run(
            "engineering_design", "tech",
            {"输入设计规格": engineering.source_text or (
                 baseline.model_dump() if self.model.config.evaluation_only else board.technical_report.sections
             ),
             "已确认需求": baseline.model_dump() if baseline else None,
             **({} if funnel.state(board) else board.design_reference_context()),
             "修改意见": engineering.feedback,
             **(funnel.scoped_input(board, traceability.specification_context(board))
                if funnel.state(board) else traceability.specification_context(board)),
             **({"对照实验": True} if self.model.config.evaluation_only else {})},
            scope_repair.Draft if funnel.state(board) else DesignSpecification,
            None if funnel.state(board) else check,
        )
        if f := funnel.state(board):
            engineering.design = engineering.design_approval = None
            try:
                spec = scope_repair.design(self.model, board, draft)
                funnel.validate_spec(board, spec, final=False)
                check(spec)
                if assumption_review.reviewed_texts(board, baseline):
                    spec.assumptions = baseline.assumptions.copy()
                engineering.design = spec
            except ValueError as exc:
                f.pending_draft = draft.model_dump()
                return self.scope_stop(state, board, "engineering_design", exc)
        else:
            engineering.design = draft
        if board.deliberation:
            engineering.design = traceability.retain_uncertainties(board, engineering.design)
        try:
            funnel.validate_spec(board, engineering.design)
            validate_baseline(baseline, engineering.design)
        except ValueError as exc:
            if not funnel.state(board):
                raise
            return self.scope_stop(state, board, "engineering_design", exc)
        recheck(self.model, board)
        engineering.design_approval = None
        return self.commit(state, "engineering_design", board, halt=False, revise=False)

    def design_confirm(self, state: GraphState) -> GraphState:
        board = self.store.board(state["run_id"], state["revision"])
        return self.confirm_engineering(state, "design_confirm", board.engineering.design)

    @staticmethod
    def approved_design_notes(board):
        return [d.reason for d in board.decisions if d.kind == "design_confirm" and d.actor == "human"
                and d.value.get("approve") and d.value.get("snapshot") == board.engineering.design_approval
                and d.value.get("risk_ack")]

    def task_decompose(self, state: GraphState) -> GraphState:
        board = self.load(state, "task_decompose")
        engineering = board.engineering
        try:
            traceability.verify_delivery(board)
        except ValueError as exc:
            if funnel.state(board):
                return self.scope_stop(state, board, "task_decompose", exc)
            raise
        old_plan, old_review = engineering.plan, engineering.plan_review
        latest_feedback = next(
            (item.value["feedback"] for item in reversed(board.decisions)
             if item.kind == "plan_confirm" and not item.value.get("approve")
             and item.value.get("feedback")),
            None,
        )
        engineering.plan = self.model.run(
            "task_decompose", "pm",
            {"设计规格": engineering.design.model_dump(),
             "当前设计人工风险确认说明": self.approved_design_notes(board),
             "报告测试用例": [c.model_dump() for c in board.technical_report.test_cases]
                              if board.technical_report else [],
             "验收映射": {r.id: {"id": r.acceptance_id, "condition": r.acceptance,
                                  "gaps": r.verification_gaps} for r in engineering.design.requirements},
             "需求来源": [link.model_dump() for link in board.deliberation.trace.links]
                         if board.deliberation and board.deliberation.trace else [],
             "需求到模块的映射": {
                 req.id: [module.id for module in engineering.design.modules
                          if req.id in module.requirement_ids]
                 for req in engineering.design.requirements
             },
             "上一版完整任务计划": old_plan.model_dump() if old_plan else None,
             "上一版评审意见": old_review.model_dump() if old_review else {},
             "最大并行任务数": engineering.max_parallel,
             "修改意见": [latest_feedback] if latest_feedback else []},
            DevelopmentPlan,
            None if funnel.state(board) else lambda plan: validate_plan(plan, engineering.design),
            # In funnel mode clean_plan removes out-of-scope tasks before validate_plan
            # checks output ownership; only a cached (already validated) plan may bypass it.
            **({"cache_validate": validate_unique_outputs} if funnel.state(board) else {}),
        )
        if funnel.state(board):
            engineering.plan_approval = None
            try:
                engineering.plan = scope_repair.clean_plan(board, engineering.plan, self.model.config)
            except ValueError as exc:
                engineering.plan = None
                return self.scope_stop(state, board, "task_decompose", exc)
        if board.outcome == "partial" and (board.stop_reason or "").startswith("冻结范围校验未通过"):
            board.outcome = None
        for task in engineering.plan.tasks:
            if not task.acceptance_ids:
                task.acceptance_ids = ["AC-" + ref for ref in task.requirement_ids]
        engineering.plan_approval = None
        # An unchanged revision cannot resolve its existing review findings.
        unchanged = old_plan is not None and old_plan.tasks == engineering.plan.tasks
        engineering.plan_review = old_review if unchanged else None
        engineering.schedule_rows = []
        board.stop_reason = (
            "这次修改未改变任务内容，已有评审意见已保留。"
            if unchanged and old_review else None
        )
        return self.commit(
            state, "task_decompose", board, halt=False, revise=False,
            plan_action="unchanged" if unchanged and old_review is not None else "",
        )

    def plan_review(self, state: GraphState) -> GraphState:
        board = self.load(state, "plan_review")
        engineering = board.engineering
        if funnel.state(board):
            try:
                scope_repair.validate_outputs(board, with_plan=True)
            except ValueError as exc:
                return self.scope_stop(state, board, "plan_review", exc)
        ids = {t.id for t in engineering.plan.tasks}

        facts = quality_metrics(engineering.plan, engineering.design) if (
            self.model.config.plan_quality and self.flow_mode(state) in {"full", "planning"}
        ) else None

        def check(review):
            if facts:
                review.check_quality(facts, legacy_mock=self.model.config.mode == "mock")
            if any(f.task_id is not None and f.task_id not in ids for f in review.findings):
                raise ValueError("评审必须引用实际任务编号。")

        action = state.get("plan_action")
        unchanged = action == "unchanged" and engineering.plan_review is not None
        if not unchanged:
            payload = {"设计规格": engineering.design.model_dump(), "任务计划": engineering.plan.model_dump()}
            if notes := self.approved_design_notes(board):
                payload["当前设计人工风险确认说明"] = notes
            if facts:
                payload["质量指标"] = facts
                payload["评分要求"] = "返回总分 score 和 dimensions 各项分数与问题，键为 coverage, granularity, description, acceptance, duplication"
            if engineering.plan_repair_snapshot == self.plan_repair_snapshot(engineering):
                previous = next((item for item in reversed(board.decisions)
                                 if item.kind == "plan_repair"
                                 and item.value.get("snapshot") == engineering.plan_repair_snapshot), None)
                if previous:
                    payload["自动修复说明"] = previous.reason
                    if previous.value.get("review_before"):
                        payload["相关评审意见"] = previous.value["review_before"]
                        payload["实际修改任务"] = previous.value["tasks"]
            if board.technical_report and engineering.design_approval is None:
                payload["已同步的技术报告"] = board.technical_report.sections
            if action == "recheck":
                request = board.decisions[-1]
                payload["复核请求"] = {
                    "编号": request.id, "核对重点": request.reason,
                    "上一轮意见": engineering.plan_review.model_dump(),
                }
            engineering.plan_review = self.model.run(
                "plan_review", "tech" if action == "recheck" else "devil", payload, PlanReview, check,
            )
        findings = [f for f in engineering.plan_review.findings if f.severity == "major"]
        manual = action == "review"
        automatic = action not in {"recheck", "repaired"}
        repair_count = 0
        for decision in reversed(board.decisions):
            if decision.kind != "plan_repair":
                break
            repair_count += 1
        followup = action == "repaired" and repair_count == 1
        can_repair = engineering.plan_repair_snapshot != self.plan_repair_snapshot(engineering)
        upstream = any(f.upstream_conflict for f in findings)
        revise = bool(findings and automatic and not (
            manual or unchanged or upstream
        ) and engineering.plan_revisions < (1 if facts else 2))
        if revise:
            engineering.plan_revisions += 1
        next_action = ""
        if findings and not revise and ((automatic and can_repair) or followup):
            next_action = "repair_followup" if followup else "repair"
        if not findings:
            board.stop_reason = None
            baseline = engineering.requirements
            if baseline and engineering.requirements_approval != fingerprint(baseline):
                next_action = "confirm_requirements"
            elif engineering.design_approval != fingerprint(engineering.design):
                next_action = "confirm_design"
            elif manual:
                engineering.plan_approval = fingerprint(engineering.plan)
                next_action = "approved"
        return self.commit(state, "plan_review", board, halt=False, revise=revise,
                           plan_action=next_action)

    @staticmethod
    def plan_repair_snapshot(engineering) -> str:
        return digest([fingerprint(engineering.design), fingerprint(engineering.plan)])

    def plan_repair(self, state: GraphState) -> GraphState:
        phase = "plan_repair"
        board = self.load(state, phase)
        engineering = board.engineering
        requirements = engineering.requirements
        design, plan = engineering.design, engineering.plan
        report = board.technical_report
        snapshot = self.plan_repair_snapshot(engineering)
        latest = board.decisions[-1] if board.decisions else None
        feedback = (
            latest.value.get("feedback", "").strip()
            if latest and latest.kind == "plan_confirm" else engineering.plan_repair_feedback
        )
        if (snapshot == engineering.plan_repair_snapshot
                and state.get("plan_action") != "repair_followup"
                and (not feedback or feedback == engineering.plan_repair_feedback)):
            return {"plan_action": "", "revise": False}
        findings = [item.model_dump() for item in engineering.plan_review.findings if item.severity == "major"]
        source = context(board)
        source.pop("已确认需求规格", None)
        if notes := self.approved_design_notes(board):
            source["当前设计人工风险确认说明"] = notes
        review = engineering.plan_review
        # A score-only block plus task-specific suggestions can use a local patch.
        targets = {f.task_id for f in review.findings if f.task_id}
        local_only = bool(targets and all(
            not f.upstream_conflict and (
                (f.task_id and f.severity == "minor") or (not f.task_id and f.issue.startswith("五维评审 "))
            )
            for f in review.findings
        ) and review.score is not None and review.score < 90)

        def apply(repair, target):
            target_engineering = target.engineering
            if local_only and (repair.requirements or repair.report_edits
                               or any(t.id not in targets for t in repair.tasks)):
                raise ValueError("局部评审只允许修改本轮指出的任务")
            unique(repair.requirements, "修复需求")
            originals = {item.id: item for item in design.requirements}
            changes = {}
            for item in repair.requirements:
                old = originals.get(item.id)
                if old is None:
                    raise ValueError("只能修复已有需求。")
                if item.quote not in old.description and item.quote not in old.acceptance:
                    raise ValueError(f"{item.id} 的原文摘录必须来自原需求或验收标准。")
                if item.acceptance != old.acceptance or item.description not in {None, old.description}:
                    changes[item.id] = item

            def update_spec(spec):
                revised = spec.model_copy(update={
                    "requirements": [
                        item.model_copy(update={
                            "description": changes[item.id].description or item.description,
                            "acceptance": changes[item.id].acceptance,
                        }) if item.id in changes else item
                        for item in spec.requirements
                    ],
                })
                scope_contract.validate_content(target, revised)
                return revised

            if changes:
                if requirements:
                    if requirements.requirements != design.requirements:
                        raise ValueError("当前规格与需求基线已经不一致，不能自动覆盖。")
                    target_engineering.requirements = update_spec(requirements)
                    target_engineering.requirements_approval = None
                    if target.deliberation:
                        traceability.verify_baseline_trace(board)
                        traceability.save_trace(
                            target, target_engineering.requirements,
                            traceability.RequirementSources(links=target.deliberation.trace.links),
                        )
                target_engineering.design = update_spec(design)
                target_engineering.design_approval = None
                if target.deliberation and target.deliberation.trace:
                    traceability.validate_ruling_links(
                        target, target_engineering.design, target.deliberation.trace.links,
                    )

            unique(repair.tasks, "修复任务")
            edits = {item.id: item for item in repair.tasks}
            if edits.keys() - {item.id for item in plan.tasks}:
                raise ValueError("只能修复已有任务。")
            target_engineering.plan = plan.model_copy(deep=True, update={
                "tasks": [
                    edits[item.id].apply_to(item)
                    if item.id in edits else item.model_copy(deep=True) for item in plan.tasks
                ],
            })
            funnel.validate_spec(target, target_engineering.design)
            validate_plan(target_engineering.plan, target_engineering.design)
            if changes and report and not repair.report_edits:
                raise ValueError("规格更正需要同步技术报告中的需求和测试。")
            if repair.report_edits:
                if not report:
                    raise ValueError("报告补丁必须对应已有报告。")
                sections = report.sections.copy()
                for edit in repair.report_edits:
                    original = report.sections.get(edit.section, "")
                    if original.count(edit.before) != 1 or sections[edit.section].count(edit.before) != 1:
                        raise ValueError(f"报告补丁需引用当前章节中唯一且未被覆盖的原文。请核对 {edit.section} 中的 {edit.before[:120]}")
                    sections[edit.section] = sections[edit.section].replace(edit.before, edit.after, 1)
                if sections != report.sections:
                    stale = changes or sections.get("需求与测试追踪") != report.sections.get("需求与测试追踪")
                    target.technical_report = report.model_copy(update={
                        "sections": sections, "test_cases": [] if stale else report.test_cases,
                    })
                    if changes:
                        for task in target_engineering.plan.tasks:
                            refreshed = {c.id for c in edits[task.id].test_cases} if task.id in edits else set()
                            task.test_cases = [c for c in task.test_cases if c.id in refreshed
                                               or c.acceptance_id not in {"AC-" + ref for ref in changes}]
                    target_engineering.design_approval = None
            if funnel.state(target):
                scope_repair.validate_outputs(target, with_plan=True)
            return target

        if local_only:
            related = {ref for t in plan.tasks if t.id in targets for ref in t.requirement_ids}
            source = {
                "用户原始想法": board.idea,
                "允许修复的任务": sorted(targets),
                "用户补充说明": feedback,
                "修复范围": "仅按本轮具体意见修改列明的任务及用例，不修改规格、报告和其他任务。",
                "关联需求": [r.model_dump() for r in design.requirements if r.id in related],
                "任务计划": {"tasks": [
                    t.model_dump() if t.id in targets else t.model_dump(
                        include={"id", "title", "depends_on", "requirement_ids", "done_criteria"})
                    for t in plan.tasks if related.intersection(t.requirement_ids)
                ]},
                "相关评审意见": [f.model_dump() for f in review.findings],
                "各维扣分点": {k: d.issues for k, d in review.dimensions.items()},
            }
        else:
            source = {**source, "规格": design.model_dump(), "任务计划": plan.model_dump(),
                 "重大评审问题": findings,
                 "相关评审意见": [f.issue for f in engineering.plan_review.findings if f.severity != "major"],
                 **({"各维扣分点": {k: d.issues for k, d in engineering.plan_review.dimensions.items()}}
                    if engineering.plan_review.dimensions else {}),
                 "需求基线": [item.model_dump() for item in requirements.requirements] if requirements else [],
                 "已有技术报告": report.sections if report else {},
                 "用户补充说明": feedback,
                 **(traceability.specification_context(board) if board.deliberation
                    and board.deliberation.problem else {})}
        try:
            repair = self.model.run(
                phase, "tech", source,
                PlanRepair, lambda proposal: apply(proposal, board.model_copy(deep=True)),
            )
        except ModelInvalidOutput:
            repair = PlanRepair(summary="自动修复未能生成可验证的更正，已保留当前草案和评审意见。")

        revised = apply(repair, board.model_copy(deep=True))
        new_snapshot = self.plan_repair_snapshot(revised.engineering)
        if new_snapshot == snapshot and revised.technical_report == report:
            engineering.plan_repair_snapshot = snapshot
            engineering.plan_repair_feedback = feedback
            board.stop_reason = " ".join(filter(None, [board.stop_reason, repair.summary]))
            return self.commit(state, phase, board, halt=False, revise=False, plan_action="")

        revised.engineering.plan_repair_snapshot = new_snapshot
        revised.engineering.plan_repair_feedback = feedback
        revised.engineering.plan_approval = None
        revised.engineering.plan_review = None
        revised.engineering.schedule_rows = []
        revised.stop_reason = None
        revised.decisions.append(Decision(
            id=f"DEC-{len(revised.decisions) + 1:03}", kind=phase, actor="agent", answered_at=time.time(),
            reason=repair.summary, value={
                "requirements": [
                    new.id for old, new in zip(
                        design.requirements, revised.engineering.design.requirements, strict=True,
                    ) if old != new
                ],
                "tasks": [
                    new.id for old, new in zip(plan.tasks, revised.engineering.plan.tasks, strict=True)
                    if old != new
                ],
                "review_before": {
                    "findings": [f.model_dump() for f in review.findings if f.task_id or f.upstream_conflict],
                    "issues": {k: v.issues for k, v in review.dimensions.items() if v.issues},
                },
                "snapshot": new_snapshot,
            },
        ))
        return self.commit(state, phase, revised, halt=False, revise=False, plan_action="repaired")

    def plan_confirm(self, state: GraphState) -> GraphState:
        board = self.load(state, "plan_confirm")
        engineering = board.engineering
        plan = engineering.plan
        expected = fingerprint(plan)
        review = engineering.plan_review
        answer = self.ask(state, "plan_confirm", expected[:12], {
            "snapshot": expected, "document": plan.model_dump(), "needs_risk_ack": False,
            "approval_blocked": bool(review and any(f.severity == "major" for f in review.findings)),
            "review_required": review is None,
            "repair_available": engineering.plan_repair_snapshot != self.plan_repair_snapshot(engineering),
            "previous_repair_feedback": engineering.plan_repair_feedback,
        })
        value = answer["value"]
        if value == {"stop": True}:
            return self.user_stop(state, "plan_confirm", board, answer)
        self.log_decision(board, "plan_confirm", answer)
        if value.get("action") == "repair_plan":
            return self.commit(state, "plan_confirm", board, halt=False, revise=False, plan_action="repair")
        if value.get("action") == "recheck_plan":
            return self.commit(state, "plan_confirm", board, halt=False, revise=False,
                               plan_action="recheck")
        if value.get("action") == "edit_plan":
            edit = PlanEdit.model_validate(value["edit"])
            engineering.plan = edited_plan(plan, edit)
            engineering.max_parallel = edit.max_parallel
            engineering.plan_approval = None
            if engineering.plan != plan:
                engineering.plan_review = None
            engineering.schedule_rows = [
                ScheduledTask.model_validate(row)
                for row in schedule(engineering.plan, engineering.max_parallel)
            ]
            return self.commit(state, "plan_confirm", board, halt=False, revise=False,
                               plan_action="saved")
        if not value["approve"]:
            engineering.plan_approval = None
            engineering.feedback.append(value["feedback"])
            engineering.plan_revisions = 0
            return self.commit(state, "plan_confirm", board, halt=False, revise=True, plan_action="")
        baseline = engineering.requirements
        needs_review = (
            review is None or engineering.design_approval != fingerprint(engineering.design)
            or (baseline is not None and engineering.requirements_approval != fingerprint(baseline))
        )
        if not needs_review:
            engineering.plan_approval = expected
        return self.commit(state, "plan_confirm", board, halt=False, revise=False,
                           plan_action="review" if needs_review else "approved")

    def orchestrate(self, state: GraphState) -> GraphState:
        board = self.load(state, "orchestrate")
        engineering = board.engineering
        if engineering.plan_approval != fingerprint(engineering.plan):
            raise ValueError("当前任务计划尚未确认。")
        try:
            traceability.verify_delivery(board, with_plan=True)
        except ValueError as exc:
            if funnel.state(board):
                return self.scope_stop(state, board, "orchestrate", exc)
            raise
        engineering.tasks = {task.id: TaskProgress() for task in engineering.plan.tasks}
        engineering.schedule_rows = [
            ScheduledTask.model_validate(row)
            for row in schedule(engineering.plan, engineering.max_parallel)
        ]
        refresh_ready(engineering)
        board.outcome, board.stop_reason = (
            "completed", "任务分解与执行编排已生成。请在任务看板启动工作并逐项验收。",
        )
        return self.commit(state, "orchestrate", board, halt=False, revise=False)

    def load(self, state: GraphState, phase: str) -> Blackboard:
        self.store.check_cancel(state["run_id"])
        self.store.set_stage(state["run_id"], phase, metadata={
            "input_revision": state["revision"],
            "rework": phase in {"plan_repair", "revise", "revise_option", "reopen_discussion"},
        })
        board = self.store.board(state["run_id"], state["revision"])
        if board.deliberation:
            board.deliberation.practical_review = self.model.config.uses_practical_review
        if self.model.config.uses_funnel:
            if (f := funnel.state(board)) and f.round and not f.initial_candidates:
                funnel.upgrade(board)
            if funnel.state(board) and phase in {"frame", "problem_explore", "problem_definition",
                                                "diverge", "cluster", "semantic_cluster", "synthesize",
                                                "divergence_gate", "supplement_divergence", "shortlist",
                                                "review_reserve", "reopen_discussion"}:
                raise ValueError("人工决策后禁止退回发散阶段")
            funnel.guard(board)
            self.model.funnel_context = funnel.context(board)
        return board

    def commit(self, state: GraphState, phase: str, board: Blackboard, **updates) -> GraphState:
        funnel.guard(board)
        if self.model.config.uses_funnel and phase != "funnel_reopen":
            expected = self.model.funnel_context.get("scope_hash")
            if expected and (not funnel.state(board) or not funnel.state(board).baseline
                             or funnel.state(board).baseline.scope_hash != expected):
                raise funnel.BaselineViolation("普通节点不能更换 H3 基线")
        revision = self.store.publish(state["run_id"], state["revision"], phase, board)
        return {"revision": revision, **updates}

    def parallel(self, task: Callable[[Role], T]) -> dict[Role, T]:
        with ThreadPoolExecutor(max_workers=self.model.config.concurrency) as pool:
            futures = {role: pool.submit(task, role) for role in ROLES}
            return {role: future.result() for role, future in futures.items()}

    @staticmethod
    def ask(state: GraphState, kind: str, key: str, payload: dict) -> dict:
        request = {
            "id": f"{state['run_id']}:{state['revision']}:{kind}:{key}",
            "kind": kind,
            "payload": payload,
        }
        answer = interrupt(request)
        validate_answer(request, answer)
        return answer

    @staticmethod
    def log_decision(board: Blackboard, kind: str, answer: dict) -> Decision:
        decision = Decision(
            id=f"DEC-{len(board.decisions) + 1:03}",
            kind=kind,
            value=answer["value"],
            reason=answer["reason"],
            actor=answer["actor"],
            answered_at=answer["answered_at"],
        )
        board.decisions.append(decision)
        return decision

    def user_stop(
        self, state: GraphState, phase: str, board: Blackboard, answer: dict
    ) -> GraphState:
        self.log_decision(board, "stop", answer)
        board.outcome, board.stop_reason = "partial", "用户选择结束当前讨论并保留结果。"
        return self.commit(state, phase, board, halt=True)

    def frame(self, state: GraphState) -> GraphState:
        board = self.load(state, "frame")
        if board.frame is None:
            known = board.frame_hints.model_dump(exclude_none=True) if board.frame_hints else {}
            if self.model.config.chat_mode and len(known) < len(Frame.model_fields):
                known = {**frame_notes(board.idea, self.model), **known}
            if len(known) == len(Frame.model_fields):
                board.frame = Frame.model_validate(known)
            elif self.exploration_enabled(state):
                board.frame = Frame.model_validate({**UNDECIDED, **known})
            else:
                payload = {"idea": board.idea, "known": known}
                answer = self.ask(state, "frame", "initial", payload)
                if answer["value"] == {"stop": True}:
                    return self.user_stop(state, "frame", board, answer)
                board.frame = Frame.model_validate(answer["value"])
                self.log_decision(board, "frame", answer)
        tier = board.deliberation.selected_tier if board.deliberation else None
        return self.commit(state, "frame", board, tier=tier or "deliberate")

    def single_direction(self, state):
        board = self.load(state, "diverge")
        payload = self.divergence_input(board, "pm")
        payload["candidate_limit"] = 1
        payload.update(board.design_reference_context())

        def validate(reply):
            if len(reply.options) != 1:
                raise ValueError("轻量流程只需一个可执行方案")
            phases.validate_divergence(board, reply)

        reply = self.model.run("diverge", "pm", payload, Divergence, validate)
        rules.cluster({"pm": phases.grounded_divergence(board, reply)}, board)
        return self.commit(state, "cluster", board)

    def problem_explore(self, state: GraphState) -> GraphState:
        board = self.load(state, "problem_explore")
        views = self.parallel(lambda role: phases.problem_view(board, role, self.model))
        ledger = board.deliberation
        ledger.problem_round += 1
        ledger.problem_views = {role: view.observations for role, view in views.items()}
        ledger.problem_ambiguity = {role: view.ambiguity for role, view in views.items() if view.ambiguity}
        return self.commit(state, "problem_explore", board)

    def problem_definition(self, state: GraphState) -> GraphState:
        board = self.load(state, "problem_definition")
        if state.get("tier") in {"direct", "modular"} and not board.deliberation.problem_views:
            board.deliberation.problem_round += 1
        phases.define_problem(board, self.model)
        return self.commit(state, "problem_definition", board)

    def adopt_scope_by_default(
        self, state: GraphState, board: Blackboard, question: dict
    ) -> GraphState:
        """自主需求入口：不打断用户，采用问题里的合理默认假设并登记为待确认项。

        默认文本会经由 ``apply_confirmed_scope`` 落成带来源的目标，保持可追溯；
        同时记入 ``deferred_confirmations``，在末端唯一一次方案确认里集中展示，
        用户仍可修改或否决。不再回到 problem_explore 循环询问。
        """
        ledger = board.deliberation
        default = question["default"]
        answer = {
            "value": {"reply": default},
            "reason": "自主需求入口：范围歧义采用合理默认，留待末端统一确认。",
            "actor": "orchestrator",
            "answered_at": time.time(),
        }
        record = self.log_decision(board, "design_clarify", answer)
        record.value.update(
            reply=default, accepted_default=True, autonomous=True,
            problem_clarification=True, problem_generation=ledger.generation,
            question=question["question"],
        )
        ledger.deferred_confirmations.append({
            "kind": "scope", "question": question["question"], "default": default,
            "decision_id": record.id, "impact": question.get("impact", ""),
        })
        board.outcome = board.stop_reason = None
        exploration.apply_confirmed_scope(board, record)
        ledger.convergence = result("CONTINUE", "首版范围采用默认假设，开始探索候选。")
        strategies.register_independent(board)
        self.store.activity(state["run_id"], "自主补全范围：已采用默认假设，末端可统一确认。")
        return self.commit(state, "problem_gate", board, revise=False, halt=False)

    def problem_gate(self, state: GraphState) -> GraphState:
        board = self.load(state, "problem_gate")
        ledger = board.deliberation
        if not ledger.problem_question:
            if ledger.convergence and ledger.convergence.status == "HUMAN_REQUIRED":
                ledger.convergence = result("CONTINUE", "首版范围已明确，开始探索候选。")
            strategies.register_independent(board)
            return self.commit(state, "problem_gate", board, revise=False, halt=False)
        question = ledger.problem_question
        verdict = result(
            "HUMAN_REQUIRED", question["question"], pending=[ledger.problem.problem_id],
        )
        ledger.convergence = verdict
        if self.model.config.autonomous_intake and not question.get("requires_user_input"):
            return self.adopt_scope_by_default(state, board, question)
        answer = self.ask(state, "design_clarify", f"problem-{ledger.generation}-{ledger.problem_round}", {
            "questions": [question], "problem_clarification": True,
        })
        if answer["value"] == {"stop": True}:
            return self.user_stop(state, "problem_gate", board, answer)
        reply = answer["value"]["reply"].strip()
        using_default = reply.rstrip("。！!") == "你决定"
        record = self.log_decision(board, "design_clarify", answer)
        record.value.update(
            reply=question["default"] if using_default else reply, accepted_default=using_default,
            problem_clarification=True, problem_generation=ledger.generation, question=question["question"],
        )
        if question.get("requires_user_input"):
            record.value["authority"] = {
                "category": question.get("user_decision", {}).get("category", "core_goal"),
                "reported_conflicts": question.get("conflicts", []),
                "basis": question.get("user_decision"),
            }
        board.outcome = board.stop_reason = None
        if self.model.config.uses_practical_review or ledger.problem_round >= self.model.config.max_problem_rounds:
            exploration.apply_confirmed_scope(board, record)
            ledger.convergence = result("CONTINUE", "首版范围已确认，开始探索候选。")
            strategies.register_independent(board)
            return self.commit(state, "problem_gate", board, revise=False, halt=False)
        return self.commit(state, "problem_gate", board, revise=True)

    def design_probe(self, state: GraphState) -> GraphState:
        board = self.load(state, "design_probe")
        probe = self.model.run("design_probe", "pm", context(board), DesignProbe)
        board.design_questions = probe.questions
        return self.commit(state, "design_probe", board)

    def design_clarify(self, state: GraphState) -> GraphState:
        board = self.load(state, "design_clarify")
        if board.design_questions:
            answer = self.ask(
                state,
                "design_clarify",
                "scope",
                {"questions": [item.model_dump(exclude_defaults=True) for item in board.design_questions]},
            )
            if answer["value"] == {"stop": True}:
                return self.user_stop(state, "design_clarify", board, answer)
            self.log_decision(board, "design_clarify", answer)
        return self.commit(state, "design_clarify", board)

    def technical_report(self, state: GraphState) -> GraphState:
        board = self.load(state, "technical_report")
        if board.outcome == "partial":
            scope = funnel.state(board)
            if scope and (board.stop_reason or "").startswith("冻结范围校验未通过"):
                scope.issues = [i for i in scope.issues
                                if not (i.artifact_type == "technical_report" and i.code in {"INVALID_ARTIFACT", "PATCH_FAILED"})]
                board.outcome = board.stop_reason = None
        f = funnel.state(board)
        if f:
            baseline = board.engineering.requirements
            if board.engineering.requirements_approval != fingerprint(baseline):
                raise ValueError("报告生成前需求审批已失效")
            traceability.verify_baseline_trace(board)
            funnel.validate_spec(board, baseline)
        try:
            board.technical_report, needs_review = build_report(self.model, board)
        except (ModelInvalidOutput, scope_repair.ScopeViolation) as exc:
            if not f:
                raise
            return self.scope_stop(state, board, "technical_report", exc)
        if f:
            board.technical_report.scope_hash = f.baseline.scope_hash
            try:
                scope_repair.validate_outputs(board)
            except ValueError as exc:
                return self.scope_stop(state, board, "technical_report", exc)
        board.outcome = "partial" if needs_review else "completed"
        board.stop_reason = (
            "已生成完整设计草案，审查中还有事项需要复核。"
            if needs_review
            else "技术报告已生成。默认设计和待验证事项已标注。"
        )
        if board.engineering:
            board.engineering.design_review_pending = needs_review
            board.outcome = None
        return self.commit(state, "technical_report", board)

    def project_probe(self, state: GraphState) -> GraphState:
        board = self.load(state, "project_probe")
        if not board.technical_report:
            raise ModelError("构建任务缺少已确认的技术报告。")
        probe = self.model.run(
            "project_probe",
            "tech",
            {**context(board), "已确认报告": board.technical_report.sections},
            DesignProbe,
        )
        board.project_questions = probe.questions
        return self.commit(state, "project_probe", board)

    def project_clarify(self, state: GraphState) -> GraphState:
        phase = "project_clarify"
        board = self.load(state, phase)
        for index, question in enumerate(board.project_questions):
            answer = self.ask(state, phase, str(index), {"questions": [question.model_dump()]})
            if answer["value"] == {"stop": True}:
                return self.user_stop(state, phase, board, answer)
            self.log_decision(board, phase, answer).value["question"] = question.question
        return self.commit(state, phase, board)

    def project_build(self, state: GraphState) -> GraphState:
        self.store.check_cancel(state["run_id"])
        board = self.store.board(state["run_id"], state["revision"])
        build = board.project_build
        if not build or not board.technical_report:
            raise ModelError("构建任务缺少已确认的技术报告。")
        if build.design_fingerprint or build.plan_fingerprint:
            eng = board.engineering
            if (not eng or not eng.design or not eng.plan
                    or build.design_fingerprint != fingerprint(eng.design)
                    or build.plan_fingerprint != fingerprint(eng.plan)
                    or eng.design_approval != build.design_fingerprint
                    or eng.plan_approval != build.plan_fingerprint):
                raise ModelError("构建来源规格或计划与确认版本不一致。")
        if build.report_hash != digest(board.technical_report.model_dump()):
            raise ModelError("技术报告与确认的版本不一致，请重新确认。")
        run_id = state["run_id"]

        def build_decision(value: dict) -> str:
            question = value.get("question")
            return f"{question}\n用户回复：{value['reply']}" if question else value["reply"]

        decisions = [
            build_decision(item.value) for item in board.decisions if item.kind == "project_clarify"
        ]

        if board.engineering and build.design_fingerprint:
            decisions.extend(self.approved_design_notes(board))
            decisions.append("按确认任务计划逐项交付文件：" + str({
                task.id: task.deliverables for task in board.engineering.plan.tasks
            }))

        def decide(question: DesignQuestion) -> str:
            kind = "project_review_clarify"
            self.store.set_stage(run_id, kind, metadata={"gate": kind})
            answer = self.ask(state, kind, "review", {"questions": [question.model_dump()]})
            if answer["value"] == {"stop": True}:
                raise ProjectDecisionStopped(answer)
            decision = self.log_decision(board, kind, answer)
            decision.value["question"] = question.question
            return build_decision(decision.value)

        try:
            result = recover_project(build, run_id)
            if result is None:
                approved = board.model_copy(
                    update={"outcome": "partial" if build.source_report_partial else "completed"}
                )
                report = export_markdown(
                    approved, self.model.config, {"name": build.source_name}, []
                )
                if board.engineering and board.engineering.design and board.engineering.plan:
                    report += "\n" + export_design_spec(
                        board.engineering.design, confirmed=True, deliberation=board.deliberation,
                    ) + "\n" + export_plan(board.engineering)
                files, notes, contract, acceptance = generate_files(
                    self.model, board.idea, report, verify_locally=build.verify_locally,
                    decisions=decisions, decide=decide,
                )
                self.store.set_stage(run_id, "project_build")
                self.store.check_cancel(run_id)
                result = write_project(
                    build, run_id, files, notes, report, contract=contract, acceptance=acceptance
                )
            self.store.set_stage(run_id, "project_build")
            self.store.activity(
                run_id, f"已写入 {len(result.files)} 个交付文件",
                kind="delivery", state="completed",
            )
        except ProjectDecisionStopped as exc:
            return self.user_stop(state, "project_build", board, exc.answer)
        except (ValueError, OSError) as exc:
            raise ModelError(f"构建未能完成。{exc}") from exc
        board.project_result = result
        from integration.delivery import delivery_evidence

        evidence = delivery_evidence(board)
        # The build run records project execution. Delivery additionally
        # requires a clean task-to-file mapping and is gated independently.
        passed = evidence["runtime"] == "passed"
        board.outcome = "completed" if passed and not result.review_notes else "partial"
        summary = result.acceptance.summary if result.acceptance else "该版本未记录运行验收。"
        board.stop_reason = f"项目已写入。{summary}"
        if evidence["runtime"] == "unverified":
            board.stop_reason += "浏览器或自动化测试未验证。"
        if evidence["deviations"]:
            board.stop_reason += "；".join(evidence["deviations"])
        if result.review_notes:
            board.stop_reason += "源码审查仍有待处理事项。"
        return self.commit(state, "project_build", board)

    def divergence_input(self, board: Blackboard, role: Role) -> dict:
        payload = {"idea": board.idea, "frame": board.frame.model_dump(),
                   **phases.exploration_context(board), **strategies.independent_payload(board, role)}
        if not (board.deliberation and board.deliberation.problem):
            payload.update(board.design_reference_context())
        if board.engineering and board.engineering.feedback:
            payload["feedback"] = board.engineering.feedback
        if self.model.config.uses_funnel:
            payload["lightweight"] = True
            payload.pop("basis_for_remaining_choices", None)
            if "problem" in payload:
                payload["problem"] = {key: payload["problem"][key]
                                      for key in ("goals", "hard_constraints", "non_goals", "scenarios")}
        return payload

    def divergence_node(self, role: Role):
        def run(state: GraphState) -> GraphState:
            board = self.load(state, "diverge")
            payload = self.divergence_input(board, role)
            if board.deliberation and board.deliberation.problem:
                payload["candidate_limit"] = self.model.config.initial_candidate_limit
            self.model.run(
                "diverge", role, payload, Divergence,
                lambda reply: phases.validate_divergence(board, reply),
            )
            return {"branches": [role]}

        return run

    def cluster(self, state: GraphState) -> GraphState:
        board = self.load(state, "cluster")
        if set(state["branches"]) != set(ROLES):
            raise RuntimeError("独立发散屏障未收到四个角色。")
        replies = {}
        has_problem = bool(board.deliberation and board.deliberation.problem)
        for role in ROLES:
            payload = self.divergence_input(board, role)
            if has_problem:
                payload["candidate_limit"] = self.model.config.initial_candidate_limit
            reply = self.model.run(
                "diverge", role, payload, Divergence,
                lambda value: phases.validate_divergence(board, value),
            )
            replies[role] = phases.grounded_divergence(board, reply)
        rules.cluster(replies, board)
        if has_problem:
            exploration.prioritize_independent_options(board, self.model.config.initial_candidate_limit)
        if not board.options and not self.exploration_enabled(state):
            board.outcome, board.stop_reason = "partial", "专家未形成可讨论候选。"
            if board.deliberation:
                board.deliberation.convergence = result("INFEASIBLE", board.stop_reason)
        return self.commit(state, "cluster", board, halt=board.outcome is not None)

    def synthesize(self, state: GraphState) -> GraphState:
        board = self.load(state, "synthesize")
        phases.synthesize(board, self.model)
        return self.commit(
            state, "synthesize", board,
            exploration_step="synthesis" if self.exploration_enabled(state) else "",
        )

    def semantic_cluster(self, state: GraphState) -> GraphState:
        board = self.load(state, "semantic_cluster")
        if board.deliberation.problem:
            semantic.classify(board, self.model)
        return self.commit(state, "semantic_cluster", board)

    def feasibility_gate(self, state: GraphState) -> GraphState:
        board = self.load(state, "feasibility_gate")
        phases.assess_feasibility(board, self.model)
        for option in board.options:
            disproved = [item.id for item in option.assumptions if item.critical and item.status == "refuted"]
            if disproved:
                option.status = "rejected"
                option.elimination_reason = f"关键假设被证据反驳 {'、'.join(disproved)}"
        rejected = {item.id for item in board.options if item.status == "rejected"}
        if state.get("negotiated"):
            if funnel.state(board) and not get_eligible_candidates(board):
                return self.infeasible(state, board, "feasibility_gate")
            update_candidates(board)
            board.shortlist = [ref for ref in board.shortlist if ref not in rejected]
        unviable = all(item.status in {"rejected", "merged", "superseded"} for item in board.options)
        if (unviable and not board.deliberation.problem) or (
            state.get("negotiated") and not board.shortlist
        ):
            board.outcome = "partial"
            board.stop_reason = "所有待比较候选均违反硬约束或存在被证据反驳的关键假设。"
            checks = [
                check.constraint_id for item in board.options if item.id in rejected
                for check in item.hard_constraint_results if check.result == "FAIL"
            ]
            board.deliberation.convergence = result("INFEASIBLE", board.stop_reason, pending=checks)
        elif state.get("negotiated") and not any(
            candidate_deliberation(board, item).scoring_eligible for item in pending_options(board)
        ):
            board.outcome, board.stop_reason = "partial", "可行性复核后，待比较候选仍有重大阻塞。"
            board.deliberation.convergence = result("STAGNATED", board.stop_reason, pending=unfinished_ids(board))
        return self.commit(state, "feasibility_gate", board, halt=board.outcome is not None)

    def divergence_gate(self, state: GraphState) -> GraphState:
        board = self.load(state, "divergence_gate")
        ledger = board.deliberation
        if not ledger.problem:
            return self.commit(state, "divergence_gate", board, revise=False)
        config = self.model.config
        if config.uses_funnel:
            ledger.divergence_quality = exploration.quality(board, config)
            return self.commit(state, "divergence_gate", board, revise=False, halt=False)
        quality = exploration.quality(board, config)
        ledger.divergence_quality = quality
        if state.get("coverage_recheck"):
            board.outcome = board.stop_reason = None
            ledger.convergence = None
        if (
            not state.get("coverage_recheck") and quality.needs_supplement
            and ledger.supplement_round < config.max_supplement_rounds
            and (not ledger.supplement_round or quality.new_contributions)
        ):
            return self.commit(state, "divergence_gate", board, revise=True)
        if not quality.candidate_ids or quality.missing_problem_ids:
            verdict = result(
                "INFEASIBLE" if not quality.candidate_ids else "STAGNATED", quality.reason,
                pending=[*quality.missing_problem_ids, *[
                    check.constraint_id for option in board.options
                    for check in option.hard_constraint_results if check.result == "FAIL"
                ]],
            )
            ledger.convergence = verdict
            board.outcome, board.stop_reason = "partial", verdict.reason
        return self.commit(state, "divergence_gate", board, revise=False, halt=board.outcome is not None,
                           coverage_recheck=False)

    def supplement_divergence(self, state: GraphState) -> GraphState:
        board = self.load(state, "supplement_divergence")
        phases.supplement(board, self.model)
        return self.commit(state, "supplement_divergence", board, exploration_step="supplement")

    def funnel_directions(self, state: GraphState, board: Blackboard) -> GraphState:
        payload = funnel.directions(board, self.model.config.funnel_target)
        f = funnel.state(board)
        if not payload:
            f.eliminated_candidates = list(f.elimination_reasons)
            return self.infeasible(state, board, "shortlist")
        if len(payload["options"]) == 1:
            answer = self.automatic({"option_ids": payload["recommended_ids"]}, "唯一可行方向")
        else:
            answer = self.ask(state, "funnel_directions", "round-1", payload)
            if answer["value"] == {"stop": True}:
                return self.user_stop(state, "shortlist", board, answer)
        value = answer["value"]
        decision = self.log_decision(board, "shortlist", {
            **answer, "value": {**value, "round": 1, "recommended_ids": payload["recommended_ids"]},
        })
        funnel.narrow(board, value["option_ids"], decision, 1)
        return self.commit(state, "shortlist", board)

    @staticmethod
    def automatic(value, reason):
        return {"value": value, "actor": "orchestrator", "reason": reason, "answered_at": time.time()}

    def infeasible(self, state, board, stage):
        reasons = dict(funnel.state(board).elimination_reasons)
        for x in board.options:
            if ids := candidate_deliberation(board, x).blocking_ids:
                reasons[x.id] = "、".join(ids)
        board.outcome = "partial"
        board.stop_reason = "无可行候选。" + "；".join(f"{k} {v}" for k, v in reasons.items())[:2000]
        board.deliberation.convergence = result("INFEASIBLE", board.stop_reason)
        return self.commit(state, stage, board, halt=True)

    def shortlist(self, state: GraphState) -> GraphState:
        board = self.load(state, "shortlist")
        if board.deliberation and self.model.config.uses_funnel:
            return self.funnel_directions(state, board)
        if board.deliberation and (board.deliberation.problem or self.model.config.evaluation_only):
            limit = self.model.config.max_review_candidates
            if self.model.config.uses_practical_review:
                limit = min(2, limit)
            board.shortlist = exploration.review_candidates(board, limit)
        elif self.model.config.internal_deliberation or len(board.options) <= 3:
            board.shortlist = [
                item.id for item in board.options if item.status not in {"rejected", "merged", "superseded"}
            ]
        else:
            answer = self.ask(
                state,
                "shortlist",
                "options",
                {"options": [item.model_dump() for item in board.options]},
            )
            if answer["value"] == {"stop": True}:
                return self.user_stop(state, "shortlist", board, answer)
            board.shortlist = answer["value"]["option_ids"]
            self.log_decision(board, "shortlist", answer)
        return self.commit(state, "shortlist", board)

    def critique(self, state: GraphState) -> GraphState:
        board = self.load(state, "critique")
        scope = set(state.get("review_targets", []))
        options = [item for item in rules.shortlisted(board) if not scope or item.id in scope]
        # Funnel cache keys include the selected scope. Legacy keys have no decision binding.
        saved = {} if funnel.state(board) else saved_critiques(
            self.store, state["run_id"], rules.critique_input(board, options),
        )
        batch_size = 3
        payloads = [
            rules.critique_input(board, options[offset:offset + batch_size])
            for offset in range(0, len(options), batch_size)
        ]

        def check_batch(role, batch, reply):
            if funnel.state(board):
                # Only critical assumptions count. Ignore incidental checks of known minor ones.
                minor = {a["id"] for x in batch["options"] for a in x["assumptions"] if not a["critical"]}
                reply.checked_assumptions = [x for x in reply.checked_assumptions if x not in minor]
            rules.validate_critique(role, batch, reply, allow_missing_checks=True)

        def review(role: Role) -> Critique:
            if role in saved:
                return saved[role]
            batches = [
                self.model.run(
                    "critique", role, rules.critique_targets(payload, role), CritiqueBatch,
                    lambda reply, batch=payload: check_batch(role, batch, reply),
                )
                for payload in payloads
            ]
            return Critique(
                reviews=[item for batch in batches for item in batch.reviews],
                objections=[item for batch in batches for item in batch.objections],
                checked_assumptions=[item for batch in batches for item in batch.checked_assumptions],
            )

        reviews = self.parallel(review)
        critic = reviews["devil"]
        checked = set(critic.checked_assumptions)
        checked.update(o.assumption_id for o in critic.objections if o.kind == "factual")
        assumption_reviews = {}
        for option in options:
            for assumption in option.assumptions:
                if assumption.critical and assumption.id not in checked:
                    assumption_reviews[assumption.id] = self.model.run(
                        "critique_assumption", "devil",
                        {"goal": board.frame.goal, "constraints": board.frame.constraints,
                         "option": {"title": option.title, "approach": option.approach},
                         "assumption": assumption.model_dump(include={
                             "id", "statement", "verification_plan",
                         })},
                        AssumptionReview,
                    )
        critic.checked_assumptions = [
            a.id for option in options for a in option.assumptions if a.critical
        ]
        rules.record_objections(board, assumption_reviews, critiques=reviews, options=options)
        if scope:
            scoped_claims = {ref for item in options for ref in item.claim_ids}
            previous_assumptions = {
                item.id for option in board.deliberation.option_history if option.id in scope
                for item in option.assumptions
            }
            for role, current in reviews.items():
                former = board.critiques.get(role)
                if former:
                    current = Critique(
                        reviews=[item for item in former.reviews if item.claim_id not in scoped_claims]
                        + current.reviews,
                        objections=[item for item in former.objections if item.option_id not in scope]
                        + current.objections,
                        checked_assumptions=[
                            ref for ref in former.checked_assumptions if ref not in previous_assumptions
                        ] + current.checked_assumptions,
                    )
                board.critiques[role] = current
        else:
            board.critiques = reviews
        return self.commit(state, "critique", board)

    def resolve(self, state: GraphState) -> GraphState:
        board = self.load(state, "resolve")
        if self.model.config.internal_deliberation:
            self.resolve_internally(board)
            return self.commit(state, "resolve", board)
        for issue in board.objections:
            needs_answer = issue.status == "needs_human" or (
                issue.status == "needs_evidence"
                and issue.severity == "major"
                and not issue.decision_id
            )
            if not needs_answer:
                continue
            answer = self.ask(state, "resolve", issue.id, {"issue": issue.model_dump()})
            if answer["value"] == {"stop": True}:
                return self.user_stop(state, "resolve", board, answer)
            decision = self.log_decision(
                board,
                "resolve",
                {
                    **answer,
                    "value": {**answer["value"], "issue_id": issue.id},
                },
            )
            issue.decision_id = decision.id
            if issue.kind == "value":
                issue.status = "resolved"
                continue
            value = answer["value"]
            if value["verdict"] == "defer":
                continue
            evidence = Evidence(
                id=f"EVD-{len(board.evidence) + 1:03}",
                source=value["source"],
                excerpt=value["excerpt"],
                judgment=value["verdict"],
            )
            board.evidence.append(evidence)
            issue.evidence_id = evidence.id
            if evidence.judgment == "supported":
                issue.status = "resolved"
            for option in board.options:
                for assumption in option.assumptions:
                    if assumption.id == issue.assumption_id:
                        assumption.status = evidence.judgment
                        assumption.evidence_ids.append(evidence.id)
        return self.commit(state, "resolve", board)

    def respond(self, state: GraphState) -> GraphState:
        board = self.load(state, "respond")
        ledger = board.deliberation
        if board.outcome == "partial":
            ledger.pause = ledger.convergence = None
            board.outcome = board.stop_reason = None
        negotiation.route_new_objections(board)
        update_candidates(board)
        scope = set(state.get("review_targets", [])) or None
        active = {item.id for item in pending_options(board, only=scope)
                  if candidate_deliberation(board, item).stalled_rounds < self.model.config.max_stalled_rounds}
        if ledger.funnel_state:
            active = {ref for ref in active if ledger.automatic_revisions.get(ref, 0)
                      < self.model.config.max_option_revisions}
        planned = negotiation.pending(board, only=active, include_minor=not ledger.negotiation_round)
        if (planned and ledger.negotiation_round >= self.model.config.negotiation_limit
                and not state.get("hard_repair")):
            if decision_policy.enabled(board):
                return self.commit(state, "respond", board, round_in_progress=False,
                                   negotiation_targets=[], evidence_submitted=False, halt=False)
            self.pause_rounds(board)
            return self.commit(state, "respond", board, halt=True, revise=False)
        if not planned:
            return self.commit(
                state, "respond", board, round_in_progress=False, negotiation_targets=[],
                evidence_submitted=False, halt=False,
            )
        ledger.negotiation_round += 1
        ledger.round_progress = progress(board)
        try:
            phases.respond(board, self.model, only=active)
        except BudgetLimit:
            if funnel.state(board) or not decision_policy.enabled(board) or scope:
                raise
            return self.commit(
                state, "respond", board, round_in_progress=False, negotiation_budget_stop=True,
                negotiation_targets=[], evidence_submitted=False, halt=False,
            )
        return self.commit(
            state, "respond", board, round_in_progress=True, evidence_submitted=False, halt=False,
            negotiation_targets=[ref for ref, issues in planned.items() if any(
                item.severity == "major" for item in issues
            )],
        )

    def revise_option(self, state: GraphState) -> GraphState:
        board = self.load(state, "revise_option")
        budget_stop = state.get("negotiation_budget_stop", False)
        if not budget_stop:
            try:
                phases.prepare_revisions(board, self.model)
            except BudgetLimit:
                if funnel.state(board) or not decision_policy.enabled(board) or state.get("review_targets"):
                    raise
                budget_stop = True
        negotiation.revise_options(board)
        return self.commit(state, "revise_option", board, negotiation_budget_stop=budget_stop)

    def review_revision(self, state: GraphState) -> GraphState:
        board = self.load(state, "review_revision")
        scope = set(state.get("review_targets", [])) or None
        budget_stop = state.get("negotiation_budget_stop", False)
        try:
            if not budget_stop:
                phases.review(board, self.model, only=scope)
                if decision_policy.enabled(board):
                    for option in pending_options(board, only=scope):
                        decision_policy.review_hard_claims(board, option, self.model)
        except BudgetLimit:
            if funnel.state(board) or not decision_policy.enabled(board) or scope:
                raise
            budget_stop = True
        existing = {(item.value.get("issue_id"), item.value.get("option_version"))
                    for item in board.decisions if item.kind == "resolve"}
        for issue in board.objections:
            key = (issue.id, issue.option_version)
            if key in existing or issue.status != "resolved" or issue.kind not in {"tradeoff", "value"}:
                continue
            if issue.decision_id and (issue.id, None) in existing:
                continue
            response = next((
                event for event in reversed(board.deliberation.events)
                if issue.id in event.target_ids and event.relation == "responds_to"
                and event.option_id == issue.option_id
                and event.option_version in {issue.option_version - 1, issue.option_version}
            ), None)
            if response is None or not issue.transitions:
                continue
            decision = self.log_decision(board, "resolve", {
                "value": {"issue_id": issue.id, "option_id": issue.option_id,
                          "option_version": issue.option_version, "choice": response.content},
                "reason": issue.transitions[-1].rationale, "actor": "agent", "answered_at": time.time(),
            })
            issue.decision_id = decision.id
        return self.commit(state, "review_revision", board, negotiation_budget_stop=budget_stop)

    def convergence_check(self, state: GraphState) -> GraphState:
        board = self.load(state, "convergence_check")
        ledger = board.deliberation
        if ledger.practical_review:
            board.outcome = board.stop_reason = None
            for option in pending_options(board):
                decision_policy.review_hard_claims(board, option, self.model)
            ledger.review_policy_version = 2
            changed = [decision_policy.defer_optional_claims(board, option) for option in pending_options(board)]
            if any(changed):
                board.outcome = board.stop_reason = None
        scope = set(state.get("review_targets", [])) or None
        pending = negotiation.pending(board, only=scope)
        reviewed = set(state.get("negotiation_targets", pending)) if state.get("round_in_progress") else None
        update_candidates(board, reviewed)
        candidates = {item.id: ledger.candidate_deliberation[item.id] for item in pending_options(board)}
        ready = any(item.scoring_eligible for item in candidates.values())
        ledger.stalled_rounds = min((candidates[ref].stalled_rounds for ref in pending if ref in candidates), default=0)
        work = any(ref in candidates and candidates[ref].stalled_rounds < self.model.config.max_stalled_rounds
                   for ref in pending)
        if ledger.funnel_state:
            work = work and any(ledger.automatic_revisions.get(k, 0) < self.model.config.max_option_revisions
                                for k in pending)
        rounds_left = ledger.negotiation_round < self.model.config.negotiation_limit
        budget_stop = state.get("negotiation_budget_stop", False)
        revise = work and rounds_left and not budget_stop and not state.get("hard_repair")
        stop = not revise and not ready and bool(candidates)
        if decision_policy.enabled(board):
            if stop and ledger.funnel_state and not budget_stop:
                return self.infeasible(state, board, "convergence_check")
            if stop and not ledger.practical_review and not budget_stop and self.reserve_candidates(board):
                ledger.convergence = result(
                    "CONTINUE", "已审候选有阻断事项，继续审查尚未评审的备选方案。",
                    pending=unfinished_ids(board),
                )
                return self.commit(
                    state, "convergence_check", board, halt=False, revise=False,
                    negotiated=True, round_in_progress=False, hard_repair=False, review_reserve=True,
                )
            if stop:
                board.outcome = "partial"
                board.stop_reason = (
                    "本次自动协商已达到轮次或停滞限制，已停止继续改写方案。"
                    "当前候选仍有阻断事项，请查看异议记录，补充证据或调整范围后再继续。"
                )
                ledger.convergence = result(
                    "BUDGET_EXHAUSTED" if budget_stop else "STAGNATED",
                    board.stop_reason, pending=unfinished_ids(board),
                )
            else:
                ledger.convergence = result(
                    "CONTINUE", "继续定向处理异议。" if revise else "结束协商并比较候选。",
                    pending=unfinished_ids(board),
                )
            return self.commit(
                state, "convergence_check", board, halt=stop, revise=revise,
                negotiated=True, round_in_progress=False, hard_repair=False, review_reserve=False,
            )
        if stop and work:
            self.pause_rounds(board)
        elif stop:
            # 协商停滞时，不再直接裸停在 partial。对 full 作业模式（含人工裁决点），
            # 把仍滞留的重大异议升级为 escalated，让后续 decision_gate 走人工裁决出口；
            # 人可「接受剩余风险」或给出修订意见，从而让流程继续走向可交付的需求规格。
            # 这样既保留"不伪装共识"的诚实性，又避免真实模型下反复修订无进展时无路可走。
            if self.model.config.escalate_on_stall:
                escalated = self.escalate_stalled_objections(board, candidates)
                if escalated and self.model.config.internal_deliberation:
                    board.outcome, board.stop_reason = None, None
                    ledger.convergence = result(
                        "HUMAN_REQUIRED", "协商未形成可核查进展，剩余重大异议转人工裁决。",
                        pending=unfinished_ids(board),
                    )
                    return self.commit(
                        state, "convergence_check", board, halt=False, revise=False,
                        negotiated=True, round_in_progress=False,
                    )
            board.outcome = "partial"
            board.stop_reason = "当前待比较候选仍有重大阻塞，协商未形成可核查进展。"
            ledger.convergence = result("STAGNATED", board.stop_reason, pending=unfinished_ids(board))
        else:
            reason = "继续处理仍有进展的候选异议。" if revise else "可放行的候选进入可行性复核和评分。"
            ledger.convergence = result("CONTINUE", reason, pending=unfinished_ids(board))
        return self.commit(
            state, "convergence_check", board, halt=stop, revise=revise,
            negotiated=True, round_in_progress=False,
        )

    @staticmethod
    def reserve_candidates(board: Blackboard) -> list[Option]:
        if board.deliberation.funnel_state or board.deliberation.reserve_review_count >= 1:
            return []
        return [
            item for item in pending_options(board, only={option.id for option in board.options})
            if item.id not in board.shortlist and exploration.complete_candidate(item)
            and candidate_deliberation(board, item).scoring_eligible
        ]

    def review_reserve(self, state: GraphState) -> GraphState:
        board = self.load(state, "review_reserve")
        option = min(self.reserve_candidates(board), key=lambda item: (
            bool(assumption_pending(board, item)), bool(constraint_pending(board, item)), item.id,
        ))
        board.shortlist.append(option.id)
        board.deliberation.reserve_review_count += 1
        board.outcome = board.stop_reason = None
        return self.commit(
            state, "review_reserve", board, halt=False, revise=False, review_targets=[option.id],
            review_reserve=False, negotiation_budget_stop=False, hard_repair=False,
        )

    @staticmethod
    def escalate_stalled_objections(board: Blackboard, candidates: dict) -> list[str]:
        """把仍在滞留、且已无法再通过协商关闭的重大异议升级为人工裁决状态。

        只处理仍开放/保留（open/retained）且属于可协商类别的重大异议；事实类异议
        仍走证据门，value/requirement 已在 route_new_objections 中升级。返回被升级编号。
        """
        from assignment1.negotiation import REVIEWABLE_KINDS

        upgraded = []
        by_option = {item.id: item for item in board.options}
        for issue in board.objections:
            option = by_option.get(issue.option_id)
            if option is None or issue.option_id not in candidates:
                continue
            if issue.severity != "major" or issue.kind not in REVIEWABLE_KINDS:
                continue
            if issue.status not in {"open", "retained"}:
                continue
            previous = issue.status
            issue.status = "escalated"
            issue.option_version = option.version
            issue.transitions.append(ObjectionTransition(
                from_status=previous, to_status="escalated",
                rationale="协商停滞，转人工裁决以决定是否接受剩余风险。",
                actor="program", option_version=option.version, created_at=time.time(),
            ))
            upgraded.append(issue.id)
        return upgraded

    @staticmethod
    def pause_rounds(board: Blackboard) -> None:
        reason = "已达到协商轮次上限。"
        board.outcome, board.stop_reason = "partial", reason
        board.deliberation.pause = DeliberationPause(kind="rounds")
        board.deliberation.convergence = result("BUDGET_EXHAUSTED", reason, pending=unfinished_ids(board))

    def resolve_internally(self, board: Blackboard) -> None:
        issues = {issue.id: issue for issue in board.objections if issue.kind != "factual"}
        if not issues:
            return

        def check(result: TradeoffDecisions) -> None:
            ids = [item.issue_id for item in result.decisions]
            if len(ids) != len(set(ids)) or set(ids) - issues.keys():
                raise ValueError("取舍决定必须引用一条有效且不重复的非事实异议。")

        result = self.model.run(
            "internal_resolution", "pm",
            {**rules.critique_input(board),
             "cross_reviews": {role: item.model_dump() for role, item in board.critiques.items()},
             "issues": [item.model_dump() for item in issues.values()]},
            TradeoffDecisions, check,
        )
        for item in result.decisions:
            decision = self.log_decision(board, "resolve", {
                "value": {"issue_id": item.issue_id, "choice": item.choice},
                "reason": item.rationale, "actor": "agent", "answered_at": time.time(),
            })
            issue = issues[item.issue_id]
            issue.status, issue.decision_id = "resolved", decision.id
        for issue in issues.values():
            if not issue.decision_id:
                issue.status = "retained"

    def score(self, state: GraphState) -> GraphState:
        board = self.load(state, "score")
        scope = set(state.get("review_targets", []))
        candidates = rules.shortlisted(board)
        if board.deliberation:
            candidates = [item for item in candidates if candidate_deliberation(board, item).scoring_eligible]
            if scope and not any(item.id in scope for item in candidates):
                scope.clear()
        options = [item for item in candidates if not scope or item.id in scope]
        batch_size = 3
        compact = bool(board.deliberation and board.deliberation.problem)
        lineage_fields = {
            "claim_ids", "change_reason", "parent_option_ids", "parent_versions", "merged_into",
        }

        def assess(role: Role) -> Scorecard:
            assessments = []
            for offset in range(0, len(options), batch_size):
                batch = options[offset:offset + batch_size]
                option_ids = [item.id for item in batch]
                objections = [o for o in board.objections if o.option_id in option_ids]
                decision_ids = {o.decision_id for o in objections}
                # Legacy resolve decisions record evidence indirectly through objections.
                evidence_ids = {o.evidence_id for o in objections} | {
                    ref for option in batch for a in option.assumptions for ref in a.evidence_ids
                }
                objection_rows = []
                for item in objections:
                    row = item.model_dump(exclude={"transitions", "reports", "created_round", "resolved_round",
                                                   "revision_count", "affected_sections", "assigned_to", "reviewer",
                                                   "category"} if compact else None)
                    if compact:
                        latest = next((
                            entry for entry in reversed(item.transitions)
                            if entry.option_version == item.option_version and entry.actor != "program"
                        ), None)
                        if latest:
                            row["latest_transition"] = latest.model_dump(include={
                                "actor", "to_status", "rationale", "evidence_ids",
                            })
                            evidence_ids.update(latest.evidence_ids)
                    objection_rows.append(row)
                payload = {
                    "idea": board.idea,
                    "frame": board.frame.model_dump(),
                    "options": [
                        item.model_dump(exclude=lineage_fields if compact else None) for item in batch
                    ],
                    "allowed_conditions": {
                        ref: rules.condition_status(board, ref) for ref in option_ids
                    },
                    "objections": objection_rows,
                    "decisions": [
                        item.model_dump() for item in board.decisions if item.id in decision_ids
                    ],
                    "evidence": [
                        item.model_dump() for item in board.evidence if item.id in evidence_ids
                    ],
                    "rubric": rules.scoring_rubric(self.model.config.weights),
                }
                result = self.model.run(
                    "score", role, payload, Scorecard,
                    lambda reply, ids=option_ids: rules.validate_score(board, reply, ids),
                )
                versions = {item.id: item.version for item in batch}
                assessments.extend(item.model_copy(update={"option_version": versions[item.option_id]})
                                   for item in result.assessments)
            if scope and (cached := board.scores.get(role)):
                current_versions = {item.id: item.version for item in candidates}
                assessments.extend(
                    entry for entry in cached.assessments if entry.option_id not in scope
                    and current_versions.get(entry.option_id) == entry.option_version
                )
                assessments.sort(key=lambda item: board.shortlist.index(item.option_id))
            return Scorecard(assessments=assessments)

        if compact and self.model.config.workflow_mode == "full" and self.model.config.deliberation_mode == "complete" and not self.model.config.uses_practical_review:
            # Settle each call's actual usage before reserving the next role's request.
            board.scores = {role: assess(role) for role in ROLES}
        else:
            board.scores = self.parallel(assess)
        if board.deliberation and board.deliberation.problem:
            board.deliberation.score_round = 1
            trade_study.evaluate(board, self.model.config)
        return self.commit(state, "score", board)

    def score_feedback(self, state: GraphState) -> GraphState:
        board = self.load(state, "score_feedback")
        config = self.model.config
        ledger = board.deliberation
        options = {item.id: item for item in rules.shortlisted(board)}
        targets = trade_study.targets(board, config.max_score_rounds)

        def reassess(role: Role):
            ids = targets.get(role, [])
            replies = []
            for offset in range(0, len(ids), 3):
                refs = ids[offset:offset + 3]
                batch = [options[ref] for ref in refs]
                relevant = set().union(*(trade_study.evidence_ids(board, item) for item in batch))
                payload = {
                    "round": ledger.score_round + 1,
                    "options": [item.model_dump() for item in batch],
                    "own_assessments": [trade_study.role_scores(board, item)[role].model_dump()
                                        for item in batch],
                    "disagreement": [ledger.score_summaries[ref].model_dump() for ref in refs],
                    "allowed_conditions": {ref: rules.condition_status(board, ref) for ref in refs},
                    "allowed_evidence_ids": {
                        item.id: sorted(trade_study.evidence_ids(board, item)) for item in batch
                    },
                    "objections": [
                        item.model_dump(exclude={"transitions"})
                        for item in board.objections if item.option_id in refs
                    ],
                    "evidence": [item.model_dump() for item in board.evidence if item.id in relevant],
                    "rubric": rules.scoring_rubric(config.weights),
                }
                try:
                    answer = self.model.run(
                        "score_feedback", role, payload, trade_study.ReassessmentBatch,
                        lambda reply: trade_study.validate_reassessment(board, role, batch, reply),
                    )
                except BudgetLimit:
                    if funnel.state(board) or not decision_policy.enabled(board):
                        raise
                    return replies, True
                except ModelInvalidOutput:
                    self.store.activity(
                        state["run_id"],
                        f"{ROLE_NAMES[role]}的补充评分未通过校验，保留对应候选的已校验评分。",
                    )
                    continue
                replies.append((batch, answer))
            return replies, False

        results = self.parallel(reassess) if config.uses_practical_review else {
            role: reassess(role) for role in targets
        }
        for role, (replies, _) in results.items():
            for batch, answer in replies:
                trade_study.record_reassessment(board, role, batch, answer)
        if any(stopped for _, stopped in results.values()):
            trade_study.evaluate(board, config)
            return self.commit(state, "score_feedback", board, negotiation_budget_stop=True)
        ledger.score_round += 1
        trade_study.evaluate(board, config)
        return self.commit(state, "score_feedback", board)

    def attestation_checkpoint(self, state):
        """Only advance over an unchanged, diagnostic-only snapshot from old select."""
        key, base = state["run_id"], state["revision"]
        latest = self.store.run(key)["revision"]
        if latest != base + 1:
            return state
        prior = self.store.board(key, base)
        current = self.store.board(key, latest)
        funnel.guard(prior)
        funnel.guard(current)
        reason = "普通节点不能更换 H3 基线"
        funnel.state(prior).spec_status = "BLOCKED"
        funnel.record_issue(prior, "baseline", "BASELINE_INTEGRITY", reason)
        prior.outcome, prior.stop_reason = "partial", reason
        if current != prior:
            return state
        self.store.activity(key, "补证复核沿用原 H3 和人工选择，保留旧版重复冻结的失败记录。")
        return {**state, "revision": latest}

    def select(self, state: GraphState) -> GraphState:
        board = self.load(state, "select")
        if board.deliberation:
            controller = DeliberationController(self.model.config)
            ai_selected = controller.recommend(board)
            if ai_selected is None:
                board.outcome, board.stop_reason = "partial", "没有通过硬约束筛查的候选。"
                board.deliberation.convergence = result("INFEASIBLE", board.stop_reason)
                return self.commit(state, "select", board, halt=True)
            rankings = rules.rankings(board, self.model.config.weights)
            if f := funnel.state(board):
                eligible = get_eligible_candidates(board)
                if f.scope_frozen:
                    # A resumed pre-fix attestation can already be scheduled at select.
                    # Preserve the human selection without re-snapshotting H3.
                    selected_id = board.deliberation.frozen_option
                    if selected_id not in eligible or ai_selected.id != selected_id:
                        board.outcome, board.stop_reason = "partial", "原锁定方向未通过补证复核，请人工复查。"
                        return self.commit(state, "select", board, halt=True)
                    if state.get("attest_confirmed"):
                        state = self.attestation_checkpoint(state)
                    return self.commit(state, "select", board, halt=False)
                rows = [{**row, **funnel.brief(board, eligible[row["option_id"]])}
                        for row in rankings if row["option_id"] in eligible]
                if f.direction_frozen or len(rows) == 1:
                    answer = self.automatic({"option_id": ai_selected.id}, "沿用已锁定或仅剩的可行方向")
                else:
                    for row in rows:
                        if row["option_id"] == ai_selected.id:
                            row["recommendation_reason"] += (
                                f"经硬约束与异议筛查，有效支持 {row['consensus']:.0%}，"
                                "综合考虑可验证前提、风险与加权评分后优先推荐。"
                            )
                    answer = self.ask(state, "select", "round-2", {
                        "rankings": rows, "recommended_id": ai_selected.id, "round": 2,
                        "blocked": {x.id: candidate_deliberation(board, x).blocking_ids
                                    for x in board.options if x.id in f.active_candidates and x.id not in eligible},
                    })
                    if answer["value"] == {"stop": True}:
                        return self.user_stop(state, "select", board, answer)
                selected = eligible[answer["value"]["option_id"]]
                record = self.log_decision(board, "select", {
                    **answer, "value": {**answer["value"], "option_version": selected.version,
                                        "recommended_id": ai_selected.id},
                })
                funnel.narrow(board, [selected.id], record, max(2, f.round))
                return self.commit(state, "select", board, halt=False)
            selected = ai_selected
            row = next(item for item in rankings if item["option_id"] == selected.id)
            score = row["score"] if row["score"] is not None else "资料不足"
            if decision_policy.enabled(board):
                board.deliberation.frozen_option = selected.id
                board.deliberation.frozen_version = selected.version
            record = self.log_decision(board, "select", {
                "value": {"option_id": selected.id, "option_version": selected.version},
                "reason": (
                    f"按硬约束、重大异议及可验证前提筛选后排序。"
                    f"综合评分 {score}，有效支持 {row['consensus']:.0%}。"
                    + (f"实现成本与复杂度：{selected.estimated_cost or selected.limitations}"[:900]
                       if decision_policy.enabled(board) else "")
                ),
                "actor": "orchestrator", "answered_at": time.time(),
            })
            if not decision_policy.enabled(board):
                traceability.record_selection(board, selected, record, self.model.config)
                board.deliberation.convergence = controller.evaluate(board, selected, signed=False)
            return self.commit(state, "select", board, halt=False)
        if self.model.config.internal_deliberation:
            ranked = rules.rankings(board, self.model.config.weights)
            selected = min(ranked, key=lambda row: (
                bool(rules.blocking_ids(board, row["option_id"])),
                row["score"] is None or row["consensus"] < 0.75,
                -(row["score"] or 0), -row["consensus"], row["option_id"],
            ))
            score = selected["score"] if selected["score"] is not None else "资料不足"
            self.log_decision(board, "select", {
                "value": {"option_id": selected["option_id"]},
                "reason": (f"优先推荐无重大阻塞且达到评分和支持门槛的方案，"
                           f"综合评分 {score}，有效支持 {selected['consensus']:.0%}。"),
                "actor": "orchestrator", "answered_at": time.time(),
            })
            return self.commit(state, "select", board)
        answer = self.ask(
            state,
            "select",
            "ranked",
            {
                "rankings": rules.rankings(board, self.model.config.weights),
                "sensitivity_changed": rules.sensitivity(board, self.model.config.weights),
                "blocking": {
                    item.id: rules.blocking_ids(board, item.id) for item in rules.shortlisted(board)
                },
            },
        )
        if answer["value"] == {"stop": True}:
            return self.user_stop(state, "select", board, answer)
        self.log_decision(board, "select", answer)
        return self.commit(state, "select", board)

    def scope_refine(self, state: GraphState) -> GraphState:
        board = self.load(state, "scope_refine")
        f = funnel.state(board)
        if not f.scope_frozen and f.scope_draft is None:
            option = get_eligible_candidates(board)[board.deliberation.frozen_option]
            self.scope_draft(board, option, f)
        return self.commit(state, "scope_refine", board, halt=False)

    def scope_draft(self, board, option, f):
        excluded = list(dict.fromkeys([*f.excluded_features, *scope_contract.exclusions(board).values()]))
        draft = self.model.run(
            "scope_refine", "pm", {"idea": board.idea, "selected": funnel.brief(board, option),
                                   "excluded": excluded},
            ScopeDraft, lambda value: funnel.prepare(value, excluded),
        )
        f.scope_draft = funnel.prepare(draft, excluded)
        f.open_questions = [x.decision_id for x in f.scope_draft.tradeoffs]
        f.current_stage = "scope"

    def waive_risk_by_default(
        self, state: GraphState, board: Blackboard, option, issue
    ) -> None:
        """自主需求入口：默认接受剩余风险，登记为待确认项，不在末端之前额外打断用户。"""
        decision = self.log_decision(board, "resolve", {
            "value": {
                "choice": "默认接受剩余风险并继续（自主需求入口）", "issue_id": issue.id,
                "option_id": option.id, "option_version": option.version, "autonomous": True,
            },
            "reason": "自主需求入口：默认接受该风险，留待末端方案确认时统一复核。",
            "actor": "orchestrator", "answered_at": time.time(),
        })
        issue.decision_id = decision.id
        move_objection(
            board, issue, option, "waived", decision.actor, decision.reason,
        )
        board.deliberation.deferred_confirmations.append({
            "kind": "risk", "question": issue.reason, "default": "接受剩余风险并继续",
            "decision_id": decision.id, "impact": issue.kind,
        })

    def decision_gate(self, state: GraphState) -> GraphState:
        board = self.load(state, "decision_gate")
        selection = next(item for item in reversed(board.decisions) if item.kind == "select")
        option = next(item for item in board.options if item.id == selection.value["option_id"])
        controller = DeliberationController(self.model.config)
        f = funnel.state(board)
        if f and not f.scope_frozen:
            if not f.scope_draft:
                # Pre-refinement checkpoint from the original three-question implementation.
                self.scope_draft(board, option, f)
            payload = funnel.question(f)
            payload["excluded_features"] = list(dict.fromkeys([
                *f.excluded_features, *scope_contract.exclusions(board).values(),
            ]))
            payload["selected_option"] = funnel.brief(board, option)
            answer = (self.ask(state, "funnel_tradeoff", "round-3", payload) if f.open_questions or state.get("tier") in {"direct", "modular"}
                      else self.automatic({"choice": "accept"}, "没有需要人工裁决的产品分歧"))
            if answer["value"] == {"stop": True}:
                return self.user_stop(state, "decision_gate", board, answer)
            scope, choices = funnel.resolve_scope(payload, answer["value"])
            record = self.log_decision(board, "funnel_tradeoff", {
                **answer, "value": {**answer["value"], **scope, "choices": choices, "round": 3},
            })
            funnel.freeze(board, record, scope)
        if decision_policy.enabled(board):
            candidate = candidate_deliberation(board, option)
            if candidate.scoring_eligible:
                opposition = {
                    role for role, score in trade_study.role_scores(board, option).items()
                    if score.stance == "oppose"
                } if rules.consensus(board, option.id) < self.model.config.min_consensus else set()
                decision_policy.adjudicate(board, option, selection, roles=opposition)
                traceability.record_selection(board, option, selection, self.model.config)
            verdict = controller.preflight(board, option)
            board.deliberation.convergence = verdict
            stop = verdict.status not in {"CONTINUE", "CONDITIONAL"}
            if stop:
                board.outcome, board.stop_reason = "partial", verdict.reason
            if verdict.status == "CONDITIONAL":
                option.status = "conditional"
            return self.commit(state, "decision_gate", board, halt=stop, checking_facts=False)
        verdict = controller.evaluate(board, option, signed=False)
        if verdict.status == "HUMAN_REQUIRED" and "USER-GOAL" not in verdict.pending_ids:
            for issue in board.objections:
                if issue.option_id != option.id or issue.option_version != option.version or issue.status != "escalated":
                    continue
                if self.model.config.autonomous_intake:
                    self.waive_risk_by_default(state, board, option, issue)
                    continue
                payload = {**issue.model_dump(exclude={"transitions"}), "kind": "value"}
                answer = self.ask(state, "resolve", f"{issue.id}-v{option.version}", {"issue": payload})
                if answer["value"] == {"stop": True}:
                    board.deliberation.convergence = verdict
                    return self.user_stop(state, "decision_gate", board, answer)
                decision = self.log_decision(board, "resolve", {
                    **answer, "value": {**answer["value"], "issue_id": issue.id,
                                        "option_id": option.id, "option_version": option.version},
                })
                issue.decision_id = decision.id
                move_objection(
                    board, issue, option, "waived", decision.actor, decision.reason,
                )
                record_event(
                    board, option, author=decision.actor, kind="ACCEPT", relation="resolves",
                    targets=[issue.id, option_ref(option), decision.id], content=answer["value"]["choice"],
                    rationale=decision.reason,
                )
            traceability.record_selection(board, option, selection, self.model.config)
            verdict = controller.evaluate(board, option, signed=False)
        board.deliberation.convergence = verdict
        stop = verdict.status not in {"CONTINUE", "CONDITIONAL"}
        if stop:
            board.outcome, board.stop_reason = "partial", verdict.reason
        if verdict.status == "CONDITIONAL":
            option.status = "conditional"
        return self.commit(state, "decision_gate", board, halt=stop)

    def draft(self, state: GraphState) -> GraphState:
        board = self.load(state, "draft")
        selection = next(item for item in reversed(board.decisions) if item.kind == "select")
        board.proposal = rules.compose(
            board, selection.value["option_id"], self.model.config.weights
        )
        if decision_policy.enabled(board):
            board.proposal.option_version = selection.value["option_version"]
            traceability.describe_recommendation(board)
        if f := funnel.state(board):
            board.proposal.sections["核心功能"] = "\n".join(f.required_features)
            board.proposal.sections["范围决策"] = "、".join(f.decision_refs)
            board.proposal.sections["首版之外"] = "、".join(f.excluded_features + f.deferred_features) or "无"
        return self.commit(state, "draft", board)

    def signoff(self, state: GraphState) -> GraphState:
        board = self.load(state, "signoff")
        proposal = board.proposal
        option_id = proposal.option_id
        if decision_policy.enabled(board):
            return self.signoff_delegated(state, board)
        blocking = rules.blocking_ids(board, option_id)
        option = next(item for item in board.options if item.id == option_id)
        snapshot = digest(proposal.model_dump())
        payload = {
            "proposal": proposal.model_dump(),
            "review_snapshot": snapshot,
            "blocking_ids": blocking,
            "conditions": rules.condition_status(board, option_id),
            "allowed_block_basis_ids": sorted(rules.signoff_basis_ids(board, option)),
            "allowed_design_quotes": decision_policy.design_text(option),
            "objections": [
                item.model_dump() for item in board.objections if item.option_id == option_id
            ],
        }
        if self.model.config.internal_deliberation:
            payload["tradeoff_decisions"] = [
                item.model_dump() for item in board.decisions
                if item.id in {issue.decision_id for issue in board.objections
                               if issue.option_id == option_id}
            ]
        def assess(role: Role) -> Signoff:
            return self.model.run(
                "signoff",
                role,
                payload,
                Signoff,
                lambda reply: rules.validate_signoff(board, reply),
            )

        if board.deliberation and board.deliberation.problem and self.model.config.workflow_mode == "full" and self.model.config.deliberation_mode == "complete":
            board.signoffs = {role: assess(role) for role in ROLES}
        else:
            board.signoffs = self.parallel(assess)
        board.review_snapshot_hash = snapshot
        if board.deliberation:
            verdict = DeliberationController(self.model.config).evaluate(board, option, signed=True)
            board.deliberation.convergence = verdict
            blockers = signoff_blockers(board, option)
            if blockers and self.model.config.internal_deliberation:
                board.proposal_review_issues = blockers
                return self.commit(state, "signoff", board, revise=False, halt=False)
            if verdict.status == "STAGNATED" and proposal.revision < self.model.config.max_draft_revisions:
                return self.commit(state, "signoff", board, revise=True)
            if verdict.status not in {"CONVERGED", "CONDITIONAL"}:
                board.outcome, board.stop_reason = "partial", verdict.reason
                return self.commit(state, "signoff", board, revise=False, halt=True)
            board.proposal_review_issues = (
                [verdict.reason, *verdict.pending_ids] if verdict.status == "CONDITIONAL" else []
            )
            return self.commit(state, "signoff", board, revise=False, halt=False)
        selected = next(
            item
            for item in rules.rankings(board, self.model.config.weights)
            if item["option_id"] == option_id
        )
        reasons = []
        if blocking:
            reasons.append(f"重大异议或关键假设待处理：{', '.join(blocking)}")
        if selected["score"] is None:
            reasons.append("选定方向评分不完整")
        if selected["consensus"] < 0.75:
            reasons.append("有效支持未达到 75%")
        if not reasons and not rules.signoffs_pass(board):
            if proposal.revision < self.model.config.max_draft_revisions:
                return self.commit(state, "signoff", board, revise=True)
            reasons.append("未获得四位专家对当前版本的有效签署")
        if self.model.config.internal_deliberation:
            board.proposal_review_issues = reasons
            board.outcome = board.stop_reason = None
            return self.commit(state, "signoff", board, revise=False)
        board.outcome = "partial" if reasons else "completed"
        board.stop_reason = "；".join(reasons) if reasons else "选定方向通过共识与版本签署门槛。"
        return self.commit(state, "signoff", board, revise=False)

    def signoff_delegated(self, state: GraphState, board: Blackboard) -> GraphState:
        ledger = board.deliberation
        option = next(item for item in board.options if item.id == board.proposal.option_id)
        controller = DeliberationController(self.model.config)
        preflight = controller.preflight(board, option)
        if preflight.status not in {"CONTINUE", "CONDITIONAL"}:
            ledger.convergence = preflight
            board.outcome, board.stop_reason = "partial", preflight.reason
            return self.commit(state, "signoff", board, revise=False, halt=True)

        snapshot = digest(board.proposal.model_dump())
        decisions = decision_policy.current_decisions(board, option)
        conditions = rules.condition_status(board, option.id)
        checks = constraint_pending(board, option)
        facts = assumption_pending(board, option)
        expected = list(dict.fromkeys([*checks, *facts, *preflight.pending_ids]))
        permitted_conditions = set(expected) | {ref for ref, verified in conditions.items() if verified}
        allowed_basis = sorted(rules.signoff_basis_ids(board, option))
        if ledger.practical_review:
            allowed_basis = [ref for ref in allowed_basis if not conditions.get(ref)]
        relevant = [o for o in board.objections if o.option_id == option.id and o.option_version == option.version]
        fact_ids = set(facts) | {
            item.id for item in relevant if item.kind == "factual" and item.status == "awaiting_evidence"
        }
        focus = {
            "pm": "首版范围、成本、实现顺序",
            "user": "用户目标、核心场景、验收与隐私",
            "tech": "架构、关键依赖、技术可行性与硬约束",
            "devil": "反证、硬性缺陷、重大剩余风险",
        }
        previous = ledger.review_source
        prior_signoffs = ledger.prior_signoffs
        board.signoffs = {}
        board.review_snapshot_hash = snapshot
        ledger.review_bindings = {}

        def assess(role: Role):
            dependencies = decision_policy.review_dependencies(board, option, role)
            old = previous.get(role)
            review = prior_signoffs.get(role)
            if (review and old and old.option_id == option.id and old.dependencies == dependencies
                    and old.review_digest == digest(review.model_dump())
                    and review.verdict in {"approve", "accept_with_reservation", "conditional"}):
                reused = old.snapshot
            else:
                reused = None
                related = [
                    item for item in relevant if decision_policy.related(item, role)
                ]
                payload = {
                    "decision_policy": True,
                    "proposal": {"option_id": option.id, "option_version": option.version,
                                 "sections": decision_policy.review_sections(board, role)},
                    "goals": [{"id": item.id, "text": item.text, "origin": item.origin}
                              for item in exploration.core_goals(board)],
                    "hard_constraints": decision_policy.constraints(board),
                    "current_assumptions": [item.model_dump() for item in option.assumptions],
                    "deferred_validation_ids": sorted(decision_policy.noncritical_fact_ids(board, option))
                    if ledger.practical_review else [],
                    "role_focus": focus[role], "review_snapshot": snapshot,
                    "expected_conditions": expected,
                    "blocking_ids": expected,
                    "conditions": conditions,
                    "allowed_block_basis_ids": allowed_basis,
                    "allowed_design_quotes": decision_policy.design_text(
                        option.model_copy(update={"features": ledger.funnel_state.required_features})
                        if ledger.funnel_state else option
                    ),
                    "objections": [item.model_dump(exclude={"transitions", "reports"}, exclude_defaults=True)
                                   for item in related],
                    "evidence": [
                        item.model_dump() for item in board.evidence if item.id in allowed_basis
                    ],
                    "tradeoff_decisions": [
                        item.model_dump() for item in decisions
                        if role in item.value["affected_roles"]
                    ],
                }
                validator = rules.normalize_practical_signoff if ledger.practical_review else rules.validate_signoff
                review = self.model.run("signoff", role, payload, Signoff, lambda reply: validator(board, reply))
                if (review.verdict == "block" and review.basis_ids and not review.design_quote
                        and set(review.basis_ids) <= fact_ids):
                    review = review.model_copy(update={
                        "verdict": "conditional", "condition_ids": review.basis_ids.copy(),
                    })
                if review.verdict == "conditional":
                    accepted = [ref for ref in review.condition_ids if ref in permitted_conditions]
                    if accepted != review.condition_ids:
                        review = review.model_copy(update={
                            "verdict": ("conditional" if accepted else
                                        "accept_with_reservation" if ledger.practical_review else "dissent"),
                            "condition_ids": accepted,
                        })
            row = ReviewBinding(
                role=role, option_id=option.id, option_version=option.version, snapshot=snapshot,
                dependencies=dependencies, review_digest=digest(review.model_dump()), reused_from=reused,
            )
            return review, row

        reviews = self.parallel(assess) if self.model.config.uses_practical_review else {
            role: assess(role) for role in ROLES
        }
        for role, (review, row) in reviews.items():
            if row.reused_from:
                ledger.review_reuse.append(row)
            ledger.review_bindings[role] = row
            board.signoffs[role] = review

        selection = next(item for item in reversed(board.decisions) if item.kind == "select")
        hard_reports = [role for role, reply in board.signoffs.items() if reply.verdict == "block"]
        if hard_reports:
            return self.route_signed_blocks(state, board, option, hard_reports)

        dissent = [role for role, reply in board.signoffs.items() if reply.verdict == "dissent"]
        if dissent and not any(reply.verdict == "reject" for reply in board.signoffs.values()):
            decision_policy.adjudicate(board, option, selection, roles=dissent, during_signoff=True)
            traceability.link_adjudications(board, option)
        verdict = controller.evaluate(board, option, signed=True)
        ledger.convergence = verdict
        blockers = signoff_blockers(board, option)
        board.proposal_review_issues = blockers or (
            [verdict.reason, *verdict.pending_ids] if verdict.status == "CONDITIONAL" else []
        )
        return self.commit(state, "signoff", board, revise=False, halt=False, hard_repair=False)

    def route_signed_blocks(self, state: GraphState, board: Blackboard, option, roles: list[Role]) -> GraphState:
        ledger = board.deliberation
        reported = {}
        for role in roles:
            review = board.signoffs[role]
            quote = review.design_quote or review.basis_ids[0]
            candidate = Objection(
                id=next_id(board, "OBJ", len(board.objections) + len(ledger.objection_history) + 1),
                author=role, option_id=option.id, option_version=option.version,
                kind="technical", severity="major", reason=review.reason, action=review.repair,
                basis_ids=review.basis_ids, hard_block_quote=quote,
            )
            existing = decision_policy.duplicate_issue(board, candidate, option)
            if existing:
                existing.reports.append({"role": role, "round": ledger.negotiation_round,
                                         "version": option.version, "report": review.model_dump()})
                reported[role] = existing
                continue
            prior = decision_policy.duplicate_issue(board, candidate, option, ignore_new_basis=True)
            if prior and prior.status in {"adjudicated", "resolved", "deferred"}:
                ledger.objection_history.append(prior.model_copy(deep=True))
                prior.basis_ids = sorted(set(prior.basis_ids) | set(candidate.basis_ids))
                prior.hard_block_quote = candidate.hard_block_quote
                prior.action = candidate.action
                prior.decision_id = None
                if role != prior.author and role not in prior.contributors:
                    prior.contributors.append(role)
                move_objection(board, prior, option, "awaiting_review", "program",
                               f"签署发现新的依据：{quote}"[:2400], reconsidering=True)
                candidate = prior
            else:
                board.objections.append(candidate)
            reported[role] = candidate
            candidate.category, candidate.assigned_to, candidate.affected_sections = decision_policy.classify(candidate)
            candidate.reviewer = negotiation.reviewer(board, option, candidate)
            if not candidate.transitions:
                candidate.created_round = ledger.negotiation_round
            decision_policy.triage(board, option, candidate)
            record_event(
                board, option, author=role, kind="CHALLENGE", relation="attacks",
                targets=[candidate.id, option_ref(option)], content=review.reason, rationale=review.repair,
            )
        decision_policy.review_hard_claims(board, option, self.model)
        verified = [issue for issue in board.objections if issue.option_id == option.id
                    and issue.option_version == option.version and issue.blocking_level == "P0"
                    and issue.status in {"open", "retained", "awaiting_review"}]
        # A validation-only concern is not a veto on writing the software. Keep the
        # original challenge in the event log and carry it into the delivery conditions.
        if ledger.practical_review and not verified and all(
            not issue.hard_block_quote and issue.blocking_level != "P0"
            for issue in reported.values()
        ):
            for role, issue in reported.items():
                review = board.signoffs[role]
                conditions = [issue.id] if issue.kind == "factual" else []
                board.signoffs[role] = Signoff(
                    verdict="conditional" if conditions else "accept_with_reservation",
                    reason=("独立复核未确认当前设计的阻断缺陷，原意见保留在验收与风险记录：" + review.reason)[:2400],
                    condition_ids=conditions,
                )
            for role, review in board.signoffs.items():
                ledger.review_bindings[role] = ReviewBinding(
                    role=role, option_id=option.id, option_version=option.version,
                    snapshot=board.review_snapshot_hash,
                    dependencies=decision_policy.review_dependencies(board, option, role),
                    review_digest=digest(review.model_dump()),
                )
            selection = next(item for item in reversed(board.decisions) if item.kind == "select")
            dissent = [role for role, review in board.signoffs.items() if review.verdict == "dissent"]
            decision_policy.adjudicate(board, option, selection, roles=dissent, during_signoff=True)
            traceability.link_adjudications(board, option)
            verdict = DeliberationController(self.model.config).evaluate(board, option, signed=True)
            ledger.convergence = verdict
            board.proposal_review_issues = signoff_blockers(board, option) or (
                [verdict.reason, *verdict.pending_ids] if verdict.status == "CONDITIONAL" else []
            )
            return self.commit(state, "signoff", board, hard_repair=False, revise=False, halt=False)
        if (verified and not ledger.hard_review_attempts.get(option.id)
                and (not ledger.funnel_state or ledger.automatic_revisions.get(option.id, 0)
                     < self.model.config.max_option_revisions)):
            ledger.hard_review_attempts[option.id] = 1
            ledger.candidate_deliberation.pop(option.id, None)
            for issue in verified:
                if issue.status == "awaiting_review":
                    move_objection(board, issue, option, "retained", "program", "缺陷已确认，进入定向修复。")
            decision_policy.archive_reviews(board)
            board.proposal = None
            return self.commit(
                state, "signoff", board, hard_repair=True, revise=False, halt=False,
                review_targets=[option.id], negotiation_budget_stop=False,
            )
        awaiting_evidence = any(
            issue.option_id == option.id and issue.option_version == option.version
            and issue.kind == "factual" and issue.status == "awaiting_evidence"
            for issue in board.objections
        )
        if not verified and awaiting_evidence:
            ledger.convergence = result(
                "CONDITIONAL", "方案签署仍需补充可核查的事实证据。",
                option, unfinished_ids(board),
            )
            board.proposal_review_issues = [board.signoffs[role].reason for role in roles]
            return self.commit(state, "signoff", board, hard_repair=False, revise=False, halt=False)
        reasons = [board.signoffs[role].reason for role in roles]
        board.proposal_review_issues = reasons
        if not verified:
            ledger.convergence = result("STAGNATED", "签署意见仍需用户核对或调整方案。", option)
            return self.commit(state, "signoff", board, hard_repair=False, revise=False, halt=False)
        board.outcome, board.stop_reason = "partial", "报告的硬性缺陷未通过本版本最终审查。"
        ledger.convergence = result(
            "STAGNATED", board.stop_reason, option,
            [item.id for item in board.objections if item.option_id == option.id
             and item.status in {"open", "retained"}],
        )
        return self.commit(state, "signoff", board, hard_repair=False, revise=False, halt=True)

    def revise(self, state: GraphState) -> GraphState:
        board = self.load(state, "revise")
        revision = self.model.run(
            "revise",
            "pm",
            {
                "proposal": board.proposal.model_dump(),
                "signoffs": {
                    role: signoff.model_dump() for role, signoff in board.signoffs.items()
                },
            },
            DraftRevision,
        )
        decision_policy.archive_reviews(board)
        board.proposal.revision += 1
        board.proposal.sections["修订与验证补充"] = (
            revision.rationale + "\n\n" + "\n".join(f"- {line}" for line in revision.changes)
        )
        return self.commit(state, "revise", board, revise=False)

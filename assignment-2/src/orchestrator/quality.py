"""Review and revise plans before a person releases them for execution."""
import json
import re

from .agent import decompose, request_json
from .contracts import parse_design_spec
from .plan import PlanError, validate_plan
from .quality_checks import DIMENSIONS as DIMENSIONS
from .quality_checks import metrics, validate_review


def review_plan(plan, facts):
    review = request_json(
        "Review this plan against its specification. Return JSON with score (integer 0-100), "
        "dimensions (exact keys coverage, granularity, description, acceptance, duplication, "
        "each with integer score and issues array), and findings (actionable strings). "
        + json.dumps({"plan": plan, "metrics": facts}, ensure_ascii=False), group="REVIEW",
    )
    return validate_review(review)


def quality_decompose(specification, max_revisions=3, threshold=90, *, previous=None):
    if not 0 <= max_revisions <= 3 or not 0 <= threshold <= 100:
        raise PlanError("修订次数须为 0–3，评分阈值须为 0–100")
    from typing import TypedDict

    from langgraph.graph import END, START, StateGraph

    class ReviewState(TypedDict, total=False):
        plan: dict
        identity: tuple
        history: list
        status: str

    if specification.lstrip("\ufeff \t\r\n").startswith("{"):
        expected = {row["id"] for row in parse_design_spec(specification)["requirements"]}
    else:
        expected = set(re.findall(r"\bR-\d+\b", specification))
    prior = previous["history"] if previous is not None else []
    last_round = max_revisions + max(0, len(prior) - 1)

    def decompose_node(state):
        plan = decompose(specification)
        return {"plan": plan, "history": [],
                "identity": (plan.get("plan_id"), plan.get("spec_id"),
                             expected or set(plan["requirement_ids"]))}

    def review_node(state):
        plan = state["plan"]
        validate_plan(plan)
        if (plan.get("plan_id"), plan.get("spec_id"), set(plan["requirement_ids"])) != state["identity"]:
            raise PlanError("计划编号、规格编号或需求集合与基线不一致")
        facts = metrics(plan)
        review = review_plan(plan, facts)
        round_index = len(state["history"])
        history = state["history"] + [
            {"round": round_index, "plan": plan, "metrics": facts, "review": review}
        ]
        if (review["score"] >= threshold and not facts["missing_implementation"]
                and not facts["missing_verification"]):
            status = "awaiting_confirmation"
        elif round_index >= last_round:
            status = "needs_manual"
        else:
            status = "revise"
        return {"history": history, "status": status}

    def revision_node(state):
        prior_plan = {key: value for key, value in state["plan"].items() if key != "specification"}
        plan = request_json(
            "Revise the task plan. Return the full plan as a single JSON object with top-level "
            "plan_id, spec_id, requirement_ids and a nonempty tasks array, not a patch or review. "
            "Keep the identifiers unchanged. Each task needs id, name, type (code/test/doc/human), "
            "owner, requirements, depends_on, outputs and acceptance. The last four are arrays "
            "of strings. Preserve all unaffected tasks. Do not repeat the specification or "
            "derived module_ids, test_requirements and acceptance_ids.\n"
            + json.dumps({"plan": prior_plan, "findings": state["history"][-1]["review"]["findings"]},
                         ensure_ascii=False)
        )
        if isinstance(plan, dict) and "tasks" not in plan and isinstance(plan.get("plan"), dict):
            plan = plan["plan"]
        if not isinstance(plan, dict):
            raise PlanError("修订结果必须是完整的任务计划对象")
        plan["specification"] = specification
        validate_plan(plan)
        return {"plan": plan}

    graph = StateGraph(ReviewState)
    graph.add_node("decompose", decompose_node)
    graph.add_node("review", review_node)
    graph.add_node("revise", revision_node)
    seed = {}
    if previous is None:
        graph.add_edge(START, "decompose")
    else:
        plan = previous["plan"]
        validate_plan(plan)
        if not prior or prior[-1]["plan"] != plan or max_revisions == 0:
            raise PlanError("续审需要有效的上一轮计划和至少一次修订")
        seed = {"plan": plan, "history": prior,
                "identity": (plan.get("plan_id"), plan.get("spec_id"),
                             expected or set(plan["requirement_ids"]))}
        graph.add_edge(START, "revise")
    graph.add_edge("decompose", "review")
    graph.add_conditional_edges("review", lambda state: state["status"], {
        "revise": "revise", "awaiting_confirmation": END, "needs_manual": END,
    })
    graph.add_edge("revise", "review")
    result = graph.compile().invoke(seed)
    return {key: result[key] for key in ("status", "history", "plan")}



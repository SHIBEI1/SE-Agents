"""Review and revise plans before a person releases them for execution."""
import json
import re

from .agent import decompose, request_json
from .contracts import parse_design_spec
from .plan import PlanError, validate_plan

DIMENSIONS = {"coverage", "granularity", "description", "acceptance", "duplication"}


def metrics(plan):
    def missing(types):
        covered = {req for task in plan["tasks"] if task["type"] in types
                   for req in task["requirements"]}
        return sorted(set(plan["requirement_ids"]) - covered)

    names = [" ".join(task["name"].casefold().split()) for task in plan["tasks"]]
    return {
        "missing_implementation": missing({"code", "doc"}),
        "missing_verification": missing({"test", "human"}),
        "duplicate_names": sorted({name for name in names if names.count(name) > 1}),
        "task_sizes": {task["id"]: {field: len(task[field])
                       for field in ("requirements", "outputs", "acceptance")}
                       for task in plan["tasks"]},
    }


def review_plan(plan, facts):
    review = request_json(
        "Review this plan against its specification. Return JSON with score (integer 0-100), "
        "dimensions (exact keys coverage, granularity, description, acceptance, duplication, "
        "each with integer score and issues array), and findings (actionable strings). "
        + json.dumps({"plan": plan, "metrics": facts}, ensure_ascii=False)
    )
    def valid_score(value):
        return type(value) is int and 0 <= value <= 100

    if not isinstance(review, dict) or not valid_score(review.get("score")):
        raise PlanError("审核总分必须为 0 到 100 的整数")
    dimensions = review.get("dimensions")
    if not isinstance(dimensions, dict) or set(dimensions) != DIMENSIONS:
        raise PlanError("审核结果缺少规定的五个维度")
    for dimension, value in dimensions.items():
        if (not isinstance(value, dict) or not valid_score(value.get("score"))
                or not isinstance(value.get("issues"), list)):
            raise PlanError(f"审核维度格式错误：{dimension}")
    if not isinstance(review.get("findings"), list):
        raise PlanError("审核建议必须是列表")
    return review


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
            "Revise the plan using these findings and coverage gaps. Return the complete "
            "plan object. Keep plan_id, spec_id and requirement_ids unchanged. "
            + json.dumps({"plan": prior_plan, "findings": state["history"][-1]["review"]["findings"]}, ensure_ascii=False)
        )
        validate_plan(plan)
        plan["specification"] = specification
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



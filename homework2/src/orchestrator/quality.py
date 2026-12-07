"""Review and revise plans before a person releases them for execution."""
import json
import re

from .agent import decompose, request_json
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


def quality_decompose(specification, max_revisions=3, threshold=90):
    if not 0 <= max_revisions <= 3 or not 0 <= threshold <= 100:
        raise PlanError("修订次数须为 0–3，评分阈值须为 0–100")
    plan = decompose(specification)
    explicit_ids = set(re.findall(r"\bR-\d+\b", specification))
    identity = (plan.get("plan_id"), plan.get("spec_id"),
                explicit_ids or set(plan["requirement_ids"]))
    history = []
    for round_index in range(max_revisions + 1):
        validate_plan(plan)
        if (plan.get("plan_id"), plan.get("spec_id"), set(plan["requirement_ids"])) != identity:
            raise PlanError("计划编号、规格编号或需求集合与基线不一致")
        facts = metrics(plan)
        review = review_plan(plan, facts)
        history.append({"round": round_index, "plan": plan, "metrics": facts, "review": review})
        if (review["score"] >= threshold and not facts["missing_implementation"]
                and not facts["missing_verification"]):
            return {"status": "awaiting_confirmation", "history": history, "plan": plan}
        if round_index < max_revisions:
            plan = request_json(
                "Revise the plan using these findings and coverage gaps. Return the complete "
                "plan object. Keep plan_id, spec_id and requirement_ids unchanged. "
                + json.dumps(history[-1], ensure_ascii=False)
            )
            validate_plan(plan)
            plan["specification"] = specification
    return {"status": "needs_manual", "history": history, "plan": plan}

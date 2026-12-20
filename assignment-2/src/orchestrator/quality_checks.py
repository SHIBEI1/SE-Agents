from .plan import PlanError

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


def validate_review(review):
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

"""Build a request projection without changing the authoritative blackboard."""
from integration.schemas import canonical

CLOSED = {"resolved", "rejected", "waived", "adjudicated", "deferred", "retained"}
SUMMARY = ("id", "version", "title", "approach", "limitations")


class ModelError(RuntimeError):
    pass


class ContextBudgetExceeded(ModelError):
    pass


def estimate_tokens(text_or_obj):
    if hasattr(text_or_obj, "model_dump"):
        text_or_obj = text_or_obj.model_dump(mode="json")
    text = text_or_obj if isinstance(text_or_obj, str) else canonical(text_or_obj)
    return (len(text.encode("utf8")) + 2) // 3


def compact_board_context(payload, option_id=None, option_version=None, *, fold=False):
    if hasattr(payload, "model_dump"):
        payload = payload.model_dump(mode="json")
    data = dict(payload)
    scope = data.get("funnel")
    if isinstance(scope, dict) and "active_candidates" in scope:
        # Scoring and review already have the binding and feature IDs.
        scope = {k: v for k, v in scope.items() if v is not None and v != [] and v != {}}
        scope.pop("rule", None)
        if scope.get("scope_frozen") and scope.get("requirements"):
            scope.pop("required_features", None)
        data["funnel"] = scope
    option = data.get("option") or {}
    proposal = data.get("proposal")
    if isinstance(proposal, dict):
        option_id = option_id or proposal.get("option_id")
        option_version = option_version or proposal.get("option_version")
    options = data.get("options") or []
    if isinstance(option, dict):
        option_id = option_id or option.get("id") or data.get("option_id")
        option_version = option_version or option.get("version") or data.get("option_version")
    if isinstance(options, list) and all(isinstance(x, dict) for x in options):
        focus = {(x.get("id"), x.get("version", 1)) for x in options}
        if option_id:
            if option_version is None:
                option_version = max((v for k, v in focus if k == option_id), default=1)
            focus = {(option_id, option_version)}
            if options:
                data["options"] = [
                    x if (x.get("id"), x.get("version", 1)) in focus else
                    {key: x[key] for key in SUMMARY if key in x} for x in options
                ]
    else:
        focus = set()
    for key in ("objections", "issues"):
        if not isinstance(data.get(key), list):
            continue
        rows = []
        for item in data[key]:
            if not isinstance(item, dict) or "status" not in item:
                rows.append(item)
                continue
            pair = (item.get("option_id"), item.get("option_version", 1))
            if item["status"] in CLOSED and pair not in focus:
                rows.append(dict(id=item.get("id"), status=item["status"], kind=item.get("kind"),
                                 summary=item.get("summary") or item.get("reason", "")[:96]))
            else:
                rows.append({k: v for k, v in item.items() if k not in {"transitions", "reports"}})
        data[key] = rows
    if fold:
        # Keep every open objection, including those carried from an earlier round.
        old = data.get("objection_history")
        if isinstance(old, list):
            data["objection_history"] = compact_board_context(
                {"objections": old}, option_id, option_version
            )["objections"]
        for key in ("history", "option_history"):
            history = data.get(key)
            if isinstance(history, list) and len(history) > 1:
                data[key] = [{"archived_count": len(history) - 1}, history[-1]]
    return data


def compact_plan_repair(payload, limit):
    """Project review inputs without changing the full plan or stored artifacts."""
    data = dict(payload)
    if "设计规格" in data and "质量指标" in data and estimate_tokens(data) > limit:
        design = dict(data["设计规格"])
        context = design.get("decision_context")
        if context and data.get("funnel"):
            # Requirements are already in the design and the signed funnel.
            design["decision_context"] = {k: v for k, v in context.items()
                                          if k not in {"user_requirements", "inferred_requirements", "inference_reasons"}}
            # Planning reviews compare the trace links and executable scenarios.
            # Keep every flow edge and acceptance assertion, omit duplicate prose.
            if design.get("requirements") and design.get("flows"):
                design["flows"] = [{k: v for k, v in flow.items() if k != "steps"}
                                   for flow in design["flows"]]
                design.pop("overview", None)
                data["规格说明"] = "流程仅列追溯关系，步骤原文已省略。以需求验收、接口契约与测试用例核对。"
            data["设计规格"] = design
            data["funnel"] = {k: v for k, v in data["funnel"].items()
                              if k not in {"aliases", "required_features", "requirements", "rule"}}
    if "需求基线" in data and data["需求基线"] == data.get("规格", {}).get("requirements"):
        data.pop("需求基线", None)
        data["基线说明"] = "需求基线与规格中的 requirements 相同。"
    for key in ("已评审选定的建设方案", "候选方案及版本", "产品可执行状态", "结构化问题定义"):
        if estimate_tokens(data) <= limit:
            return data
        data.pop(key, None)
    if estimate_tokens(data) <= limit:
        return data
    report_key = "已同步的技术报告" if "已同步的技术报告" in data else "已有技术报告"
    report = data.get(report_key) or {}
    if not report:
        return data
    focus = canonical([data.get(k) for k in (
        "重大评审问题", "各维扣分点", "用户补充说明", "自动修复说明", "复核请求", "相关评审意见",
    )])
    selected = {}
    data[report_key] = selected
    data["报告说明"] = "仅展示相关原文行。只能引用已提供的原文，不能推断其他章节缺失。"
    # Keep exact lines across sections so repeated contradictions can be patched together.
    phrases = {focus[i:i+4] for i in range(len(focus) - 3)}
    ranked = []
    for name, body in report.items():
        for line in body.splitlines():
            hits = sum(line[i:i+4] in phrases for i in range(len(line) - 3))
            if line.strip() and (hits or name in focus):
                ranked.append((hits + 10 * (name in focus), name, line))
    # This is a soft projection target. Allow room for direct evidence if the
    # mandatory payload already fills it. prepare_input still enforces the hard limit.
    remaining = max(2000, limit - estimate_tokens(data))
    for _, name, line in sorted(ranked, key=lambda entry: -entry[0]):
        cost = estimate_tokens([name, line]) + 4
        if cost <= remaining:
            selected[name] = (selected[name] + "\n" if name in selected else "") + line
            remaining -= cost
    return data


def prepare_input(system, payload, repair, limit):
    content = canonical(payload) + repair
    if estimate_tokens(system + content) > limit:
        payload = compact_board_context(payload, fold=True)
        content = canonical(payload) + repair
        if estimate_tokens(system + content) > limit:
            raise ContextBudgetExceeded(f"结构化折叠后输入仍超过 {limit} tokens，已阻止发送")
    return payload, content


def cached_tokens(usage):
    usage = usage or {}
    details = usage.get("prompt_tokens_details") or {}
    count = details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens")
    return count if type(count) is int and count > 0 else 0

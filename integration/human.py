from __future__ import annotations

from integration.planning import DevelopmentPlan, PlanEdit, edited_plan
from integration.schemas import Frame, canonical

DEVELOPMENT_QUESTIONS = {"design_clarify", "project_clarify", "project_review_clarify"}
APPROVAL_QUESTIONS = {"proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"}
FUNNEL_QUESTIONS = {"funnel_directions", "funnel_tradeoff"}
CONDITION_QUESTION = "condition_attest"


def validate_answer(request: dict, answer: dict) -> None:
    if not isinstance(answer, dict) or answer.get("request_id") != request["id"]:
        raise ValueError("该回答不匹配当前请求。请刷新后重试。")
    reason = answer.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 2400:
        raise ValueError("请填写有效的理由（最多 2400 字符）。")
    value = answer.get("value")
    if not isinstance(value, dict):
        raise ValueError("请提交有效的回答。")
    edit_request = request["kind"] == "plan_confirm" and value.get("action") == "edit_plan"
    if len(canonical(value)) > (50_000 if edit_request else 12_000):
        raise ValueError("请提交有效的回答。")
    if value == {"stop": True}:
        return
    kind = request["kind"]
    payload = request["payload"]
    if kind in FUNNEL_QUESTIONS or (kind == "select" and payload.get("round") == 2):
        for key in ("custom_decision", "preferences"):
            if key in value and (not isinstance(value[key], str) or len(value[key]) > 2400):
                raise ValueError("补充意见须为最多 2400 字符的文本")
        if kind != "funnel_tradeoff" and (value.get("required_features") or value.get("deferred_features")
                                         or (kind == "select" and value.get("excluded_features"))):
            raise ValueError("请在首版取舍时提交功能调整")
    if kind == "plan_confirm" and value.get("action") in ("edit_plan", "recheck_plan", "repair_plan"):
        if value.get("snapshot") != payload["snapshot"]:
            raise ValueError("任务计划已更新，请刷新后重试。")
        if value["action"] == "recheck_plan":
            if not payload.get("approval_blocked"):
                raise ValueError("当前任务计划没有需要重新核对的重大评审意见。")
            return
        if value["action"] == "repair_plan":
            feedback = value.get("feedback", "")
            if not isinstance(feedback, str) or len(feedback) > 2400:
                raise ValueError("补充说明须为最多 2400 字符的文本。")
            if not payload.get("approval_blocked") or (
                not payload.get("repair_available", True)
                and (not feedback.strip() or feedback.strip() == payload.get("previous_repair_feedback"))
            ):
                raise ValueError("当前版本没有待自动修复的新信息。")
            return
        edit = PlanEdit.model_validate(value.get("edit"))
        edited_plan(DevelopmentPlan.model_validate(payload["document"]), edit)
        return
    if kind == "proposal_confirm" and value.get("action") == "provide_evidence":
        if value.get("snapshot") != payload["snapshot"]:
            raise ValueError("证据必须提交到当前方案版本。")
        issues = value.get("issue_ids", [value.get("issue_id")])
        if (not isinstance(issues, list) or not issues
                or any(not isinstance(item, str) or item not in payload.get("evidence_targets", {})
                       for item in issues) or len(set(issues)) != len(issues)):
            raise ValueError("请选择本方案仍待核查的事实异议。")
        if value.get("verdict") not in ("supported", "refuted", "inconclusive") or any(
            not isinstance(value.get(field), str) or not 1 <= len(value[field].strip()) <= 2400
            for field in ("source", "excerpt")
        ):
            raise ValueError("请填写核查结论、可核对的来源和内容摘要。")
        return
    if kind == "funnel_assumption":
        from assignment1.funnel import validate_scope_text

        if value.get("ref") != payload["ref"] or value.get("snapshot") != payload["snapshot"]:
            raise ValueError("假设或规格已更新，请核对当前条目。")
        action = value.get("action")
        allowed = {"action", "ref", "snapshot"}
        if action == "edit":
            allowed.add("statement")
            text = value.get("statement")
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1200:
                raise ValueError("请填写修正后的假设，最多 1200 字。")
            if text.strip() == payload["statement"]:
                raise ValueError("内容未变化，可以直接确认原文。")
            validate_scope_text(payload["scope"], payload["hard_constraints"], [("修正内容", text)])
        elif action != "confirm":
            raise ValueError("请确认或修改当前假设。")
        if payload["needs_evidence"]:
            allowed.update({"source", "excerpt"})
            if any(not isinstance(value.get(k), str) or not 1 <= len(value[k].strip()) <= 1200
                   for k in ("source", "excerpt")):
                raise ValueError("请提供可以核对的依据来源和摘要。")
        if set(value) != allowed:
            raise ValueError("只能处理当前假设，不能同时改变已冻结范围。")
        return
    if kind in {"proposal_confirm", "requirements_confirm"} and value.get("action") == "review_assumptions":
        if not payload.get("review_count") or value != {
            "action": "review_assumptions", "snapshot": payload["snapshot"],
        }:
            raise ValueError("当前版本没有可核对的假设。")
        return
    if kind == CONDITION_QUESTION:
        # 待验证条件人工书面确认：逐条给出核查结论与可核对依据，并签署确认人。
        if value.get("snapshot") != payload["snapshot"]:
            raise ValueError("待确认条件已更新，请刷新后重新核对。")
        confirmor = value.get("confirmor")
        if not isinstance(confirmor, str) or not 2 <= len(confirmor.strip()) <= 120:
            raise ValueError("请填写确认人（2–120 字符），书面确认须可追溯到人。")
        items = value.get("conditions")
        required = set(payload["conditions"])
        if (not isinstance(items, list) or not items
                or any(not isinstance(item, dict) for item in items)):
            raise ValueError("请逐条书面确认全部待验证条件。")
        seen = set()
        for item in items:
            ref = item.get("ref")
            if ref not in required or ref in seen:
                raise ValueError("确认项与待验证条件不匹配或重复。")
            seen.add(ref)
            if item.get("verdict") not in ("supported", "refuted"):
                raise ValueError("请对每条条件给出成立或不成立的核查结论。")
            for field in ("source", "excerpt"):
                text = item.get(field)
                if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2400:
                    raise ValueError("请填写可核对的来源与书面确认内容摘要。")
        if seen != required:
            raise ValueError("尚有未确认的待验证条件，请逐条书面确认后再提交。")
        return
    if kind == "funnel_reopen":
        if type(value.get("approve")) is not bool or set(value) != {"approve"}:
            raise ValueError("必须明确批准或拒绝当前范围变更")
        return
    if kind in APPROVAL_QUESTIONS:
        if kind == "proposal_confirm" and payload.get("scope_frozen") and not value.get("approve"):
            raise ValueError("已冻结方案请通过变更申请调整")
        if type(value.get("approve")) is not bool or value.get("snapshot") != payload["snapshot"]:
            raise ValueError("确认必须对应当前规格或任务计划版本。")
        if value["approve"] and payload.get("approval_blocked"):
            if kind == "proposal_confirm":
                blockers = " ".join(payload.get("approval_blocking_reasons", []))
                raise ValueError(f"当前方案签署未通过，请补充材料或退回修改。{blockers}")
            raise ValueError("计划还有重大评审问题，请先修复并复核。")
        if value["approve"] and payload.get("needs_risk_ack") and value.get("risk_ack") is not True:
            raise ValueError("请先查看并确认遗留风险。")
        feedback = value.get("feedback", "")
        if not isinstance(feedback, str) or len(feedback) > 2400:
            raise ValueError("修改意见须为最多 2400 字符的文本。")
        if not value["approve"] and not feedback.strip():
            raise ValueError("退回时请填写修改意见。")
        if kind == "proposal_confirm" and not value["approve"] and "feedback_scope" in value:
            scope = value["feedback_scope"]
            if scope not in ("auto", "goal", "scope", "candidate", "technical", "wording"):
                raise ValueError("请选择有效的修改范围。")
            if option_id := value.get("option_id"):
                if scope not in ("candidate", "technical") or (
                    not isinstance(option_id, str) or option_id not in payload.get("feedback_options", {})
                ):
                    raise ValueError("指定的候选不存在或与修改范围不匹配。")
    elif kind in DEVELOPMENT_QUESTIONS:
        reply = value.get("reply")
        if not isinstance(reply, str) or not 1 <= len(reply.strip()) <= 2400:
            raise ValueError("请用自然语言回复。")
        if reply.strip().rstrip("。！!") == "你决定" and any(
            question.get("user_decision", {}).get("category") in {"authorization", "missing_fact"}
            for question in payload["questions"]
        ):
            raise ValueError("请明确回复这项授权或补充实际情况。")
    elif kind == "frame":
        Frame.model_validate(value)
    elif kind == "shortlist":
        options = value.get("option_ids")
        available = {item["id"] for item in payload["options"]}
        if (
            not isinstance(options, list)
            or not 1 <= len(options) <= 3
            or any(not isinstance(item, str) for item in options)
            or len(set(options)) != len(options)
            or not set(options) <= available
        ):
            raise ValueError("请选择 1–3 个不同的有效候选。")
    elif kind == "funnel_directions":
        # 第一轮方向筛选：用户从发散出的方向里选 1-3 个继续深入，其余归档。
        choices = value.get("option_ids")
        available = {item["id"] for item in payload["options"]}
        if (
            not isinstance(choices, list)
            or not 1 <= len(choices) <= 3
            or any(not isinstance(item, str) for item in choices)
            or len(set(choices)) != len(choices)
            or not set(choices) <= available
        ):
            raise ValueError("请选择 1–3 个不同的有效方向继续讨论。")
        from assignment1.funnel import check_lists

        check_lists(value)
        excluded = value.get("excluded_ids", [])
        if (not isinstance(excluded, list) or not all(isinstance(x, str) for x in excluded)
                or set(excluded) - available or set(choices) & set(excluded)):
            raise ValueError("方向排除项无效或与保留项冲突")
        if not isinstance(value.get("preferences", ""), str):
            raise ValueError("偏好应为文本")
        if not isinstance(value.get("keep_recommended", True), bool):
            raise ValueError("推荐标记须为布尔值。")
    elif kind == "select":
        if value.get("option_id") not in [item["option_id"] for item in payload["rankings"]]:
            raise ValueError("请选择评分阶段中的有效候选。")
    elif kind == "funnel_tradeoff":
        # 第三轮取舍确认：AI 已给出推荐，用户可采纳、改选或给出自己的范围意见。
        choice = value.get("choice")
        if choice not in ("accept", "alternative", "custom"):
            raise ValueError("请选择采纳推荐、替代方案或自行给出意见。")
        if choice == "alternative" and value.get("option_id") not in payload.get("alternatives", []):
            raise ValueError("请选择有效的替代方案。")
        if "required" in payload:
            from assignment1.funnel import resolve_scope

            resolve_scope(payload, value)
        if choice == "custom" and (
            not isinstance(value.get("custom_decision"), str)
            or not 4 <= len(value["custom_decision"].strip()) <= 2400
        ):
            raise ValueError("请填写 4–2400 字符的范围意见。")
    elif kind == "resolve":
        if payload["issue"]["kind"] == "value":
            choice = value.get("choice")
            if not isinstance(choice, str) or not choice.strip() or len(choice) > 2400:
                raise ValueError("请填写实际偏好或裁决。")
        else:
            verdict = value.get("verdict")
            if not isinstance(verdict, str) or verdict not in {
                "supported",
                "refuted",
                "inconclusive",
                "defer",
            }:
                raise ValueError("请选择事实核查结论。")
            if verdict != "defer" and any(
                not isinstance(value.get(field), str)
                or not value[field].strip()
                or len(value[field]) > 2400
                for field in ("source", "excerpt")
            ):
                raise ValueError("请填写可核对的来源与内容摘要。")
    else:
        raise ValueError("不支持的人工请求。")

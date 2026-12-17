from __future__ import annotations

import re

from integration.human import (
    APPROVAL_QUESTIONS,
    DEVELOPMENT_QUESTIONS,
    FUNNEL_QUESTIONS,
    validate_answer,
)
from integration.models import ModelError, ModelRunner
from integration.presentation import EVIDENCE, zh
from integration.schemas import FrameNotes

LABELS = {"audience": "目标用户", "goal": "目标", "constraints": "限制"}
UNDECIDED = {
    "audience": "目标用户待确定",
    "goal": "改善目标待确定",
    "constraints": "范围与限制待确定",
}
DEFER_FRAME = {"还没定", "还没定，先分析", "先分析", "暂不确定"}
ALIASES = {
    "目标用户": "audience",
    "用户": "audience",
    "使用者": "audience",
    "目标": "goal",
    "希望改善的结果": "goal",
    "要解决的问题": "goal",
    "范围与限制": "constraints",
    "限制": "constraints",
    "约束": "constraints",
    "核查结论": "verdict",
    "结论": "verdict",
    "材料来源": "source",
    "来源": "source",
    "材料摘要": "excerpt",
    "摘要": "excerpt",
}
LABELED = re.compile(r"(?<![\w])(" + "|".join(ALIASES) + r")\s*[：:]\s*")
CHINESE_DIGITS = str.maketrans("一二三四五六七八九", "123456789")


def labeled_fields(text: str) -> dict[str, str]:
    matches = list(LABELED.finditer(text))
    fields = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = text[match.end() : end].strip(" \t\n，；。")
        if value:
            fields[ALIASES[match[1]]] = value
    return fields


def frame_notes(text: str, model: ModelRunner) -> dict[str, str]:
    fields = {key: value for key, value in labeled_fields(text).items() if key in LABELS}
    phrases = {
        "audience": r"^(?:给(.+?)用|(?:面向|用户是|目标用户是)(.+))$",
        "goal": r"^(?:希望|想要|想|主要解决)(.+)$",
        "constraints": r"^((?:没有|暂无)(?:额外)?限制|(?:[0-9一二三四五六七八九十]+)(?:周|天|个月)内?.+)$",
    }
    for clause in re.split(r"[，。；,;\n]", text):
        for key, pattern in phrases.items():
            if key not in fields and (match := re.fullmatch(pattern, clause.strip())):
                fields[key] = next(value for value in match.groups() if value).strip()
    if len(fields) == len(LABELS) or model.config.mode == "mock":
        return fields

    def check(notes: FrameNotes) -> None:
        if any(value and value not in text for value in notes.model_dump().values()):
            raise ValueError("摘录必须来自用户原话。")

    try:
        extracted = model.run("chat_frame", "pm", {"用户原话": text}, FrameNotes, check)
    except ModelError:
        return fields
    return {**extracted.model_dump(exclude_none=True), **fields}


def question_text(request: dict) -> str:
    kind, payload = request["kind"], request["payload"]
    if kind == "funnel_assumption":
        instructions = ("请填写依据来源和摘要，提交后复核。"
                        if payload["needs_evidence"] else "回复「确认」或「修改为 新内容」。")
        return (f"**核对假设 {payload['step']} / {payload['total']}**\n\n"
                f"{payload['statement']}\n\n{payload['hint']}\n\n{instructions}")
    if kind == "condition_attest":
        lines = [
            "**人工书面确认待验证条件**",
            "以下条件尚未验证；门禁要求可核对的证据。请逐条写出数据来源/授权的书面依据，"
            "并签署确认人（可以是老师、项目负责人或数据授权方）。",
        ]
        for ref, text in payload["conditions"].items():
            lines.append(f"- **{ref}**　{text}")
        lines.append("确认后，这些书面依据将作为 supported 证据提交独立复核，而不是跳过门禁。")
        lines.append("请用表单提交；也可按以下格式逐行回复：\n"
                     "确认人：姓名\nC1 | 支持 | 来源 | 摘要")
        return "\n\n".join(lines)
    if kind == "requirements_confirm" and payload.get("review_count"):
        return "请审阅需求规格。你可以逐条核对假设，或直接确认当前规格。"
    if kind == "funnel_reopen":
        from assignment1.funnel import REOPEN_CAUSES

        return (f"**是否批准范围变更？** {REOPEN_CAUSES[payload['cause']]}。"
                f"依据为 {payload['evidence']}。仅调整 {payload['name']} → {payload['target']}。"
                f"影响 {'、'.join(payload['affected'])}。回复「批准」或「拒绝」。")
    if kind == "proposal_confirm":
        return "已汇总一个推荐方案。你可以确认产品方向、调整方向或补充实际需求。"
    if kind == "plan_confirm" and payload.get("approval_blocked"):
        if payload.get("repair_available", True):
            return "任务计划发现了需要解决的问题。点击「让 Agent 自动修复」即可，无需填写技术意见。"
        return "当前版本仍有待解决问题，已保存修复记录和评审意见。可补充你期望的使用行为，或复核当前计划。"
    if kind == "plan_confirm" and payload.get("review_required"):
        return "已保存排期草案。确认时，质疑者会先复核这版计划。"
    if kind in APPROVAL_QUESTIONS:
        return "请审阅下方当前版本，确认后进入下一阶段，也可以填写修改意见退回。"
    if kind in DEVELOPMENT_QUESTIONS:
        intro = {
            "design_clarify": "",
            "project_clarify": "构建前，有一个实现方向想请你确认。\n\n",
            "project_review_clarify": "初版源码已生成。审查时发现一个使用上的取舍。\n\n",
        }[kind]
        blocks = []
        for item in payload["questions"]:
            options = "\n".join(
                f"  - {index}. {option}" for index, option in enumerate(item.get("options", []), 1)
            )
            block = f"- **{item['question']}**\n  - {item['impact']}\n  - 默认建议：{item['default']}"
            blocks.append(f"{block}\n{options}" if options else block)
        questions = "\n\n".join(blocks)
        if payload.get("problem_clarification"):
            return f"{questions}\n\n请选择首版范围，也可以直接填写，或采用建议范围继续。"
        return f"{intro}{questions}\n\n可以直接回答，也可以选「你决定」采用默认建议。"
    if kind == "frame":
        known = payload.get("known", {})
        missing = [label for key, label in LABELS.items() if key not in known]
        labels = "、".join(missing)
        examples = {
            "目标用户": "目标用户：在校学生",
            "目标": "目标：减少重复预约",
            "限制": "限制：四周内完成课程演示",
        }
        sample = "；".join(examples[label] for label in missing)
        return (
            f"还需要确认**{labels}**。例如「{sample}」。\n\n"
            "这些内容也可以在比较方向时再定。回复「先分析」即可继续。"
        )
    if kind == "funnel_directions" or (kind == "select" and payload.get("round") == 2):
        comparing = kind == "select"
        rows = payload["rankings" if comparing else "options"]
        recommended = [payload["recommended_id"]] if comparing else payload["recommended_ids"]
        lines = ["**第二轮 · 确定唯一方案**" if comparing else "**第一轮 · 保留 1 至 3 个方向**"]
        for index, item in enumerate(rows, 1):
            ref = item.get("id", item.get("option_id"))
            label = " · AI 推荐" if ref in recommended else ""
            block = [f"{index}. **{item['title']}** {ref} v{item.get('version', 1)}{label}"]
            if comparing:
                block.append(f"评分 {item['score'] if item['score'] is not None else '待核查'}")
            fields = [("定位", "approach"), ("用户", "audience"), ("场景", "scenario"),
                      ("解决的问题与价值", "value"), ("功能", "features"), ("成本", "estimated_cost"),
                      ("风险与不足", "limitations")]
            if comparing:
                fields += [("优势", "benefits"), ("可行性", "feasibility"), ("数据依赖", "data_dependency"),
                           ("已解决", "resolved"), ("未解决", "unresolved")]
            fields.append(("推荐依据" if label else "评估依据", "recommendation_reason"))
            for title, key in fields:
                value = item.get(key)
                if isinstance(value, list):
                    value = "、".join(value) or "无"
                if value:
                    block.append(f"- **{title}**　{value}")
            lines.append("\n".join(block))
        if payload.get("blocked"):
            lines.append("硬性阻塞，不能选择 " + str(payload["blocked"]))
        lines.append("回复「采纳推荐」或「选 1」。" if comparing else
                     "回复「采纳推荐」或「选 1 和 2」，可附「；偏好 低成本；排除 某功能」。")
        return "\n\n".join(lines)
    if kind == "funnel_tradeoff":
        lines = ["**第三轮 · 确认首版功能范围**"]
        if "required" not in payload:
            return payload.get("recommendation", "请确认首版范围。")
        for label, key in [("首版核心功能", "required"), ("操作流程", "flow"), ("数据来源", "data_sources"),
                           ("风险", "risks"), ("已排除", "excluded_features"), ("已延期", "deferred")]:
            value = payload[key]
            lines.append(f"**{label}**　" + (("、".join(value) or "无") if isinstance(value, list) else value))
        for item in payload["tradeoffs"]:
            lines.append(f"**{item['decision_id']} · {item['title']}**\n\n{item['description']}")
            lines.append("\n".join(f"- {o['id']}　{o['label']}" for o in item["options"]))
            lines.append(f"推荐 **{item['recommended_option']}**　{item['recommendation_reason']}\n\n"
                         f"体验　{item['user_impact']}　成本　{item['cost_impact']}　风险　{item['risk_impact']}")
        lines.append("回复「确认」全部采纳，或按「决策编号=选项编号；增加 功能名；延期 功能名；排除 功能名」一次提交。")
        return "\n\n".join(lines)
    if kind in {"shortlist", "select"}:
        options = payload.get("options", []) if kind == "shortlist" else payload["rankings"]
        if kind == "shortlist":
            intro = "有多个候选方向。请回复要比较的 1 到 3 个编号，例如「选 1 和 2」。"
        else:
            intro = "候选方向已比较完毕。你想按哪一个起草方案？可以回复「选 1」并附上理由。"
        lines = [intro]
        for index, item in enumerate(options, 1):
            label = zh(item["title"])
            if kind == "select":
                score = item["score"]
                label += f" · {score:.2f} 分" if score is not None else " · 资料不足"
                if payload.get("blocking", {}).get(item["option_id"]):
                    label += " · 有待核查事项"
            lines.append(f"{index}. {label}")
        return "\n\n".join(lines)
    issue = payload["issue"]
    if issue["kind"] == "value":
        return f"**需要你决定一项取舍**\n\n{zh(issue['reason'])}\n\n{zh(issue['action'])}"
    return (
        f"**有一项事实需要核查**\n\n{zh(issue['reason'])}\n\n{zh(issue['action'])}\n\n"
        "可以回复「暂无材料」。如果有材料，请写上「结论：支持／反驳／不确定」「来源」和「摘要」。"
    )


def option_choices(text: str, items: list[dict], *, multiple: bool) -> list[str]:
    # Numbering is the order shown in the chat. IDs are also accepted explicitly.
    head = text
    if not multiple:
        head = re.split(r"[，。；,;\n]\s*(?=(?:因为|理由|考虑到|先|这样))", text, maxsplit=1)[0]
    selected = set()
    for item in items:
        identifier = item.get("id", item.get("option_id"))
        identifier_pattern = re.escape(identifier)
        if (multiple and re.search(rf"(?<![A-Z0-9]){identifier_pattern}(?![0-9])", head, re.I)) or (
            not multiple
            and re.fullmatch(
                rf"(?:我)?(?:选择|选|用)?\s*{identifier_pattern}[。！!]?",
                head,
                re.I,
            )
        ):
            selected.add(identifier)
        title = item["title"]
        if head.strip() == title or re.fullmatch(
            r"(?:我)?(?:选择|选|用)\s*" + re.escape(title), head
        ):
            selected.add(identifier)
    normalized = head.translate(CHINESE_DIGITS).strip()
    numbers = re.fullmatch(
        r"(?:我)?(?:选择|选|用)?\s*(?:方案)?\s*(?:第)?\s*(\d+)(?:\s*(?:个|号|项|种|方案))?"
        r"((?:\s*[、,，和及]\s*\d+)*)[。！!]?",
        normalized,
    )
    if numbers:
        for number in re.findall(r"\d+", numbers[1] + numbers[2]):
            index = int(number)
            if 1 <= index <= len(items):
                item = items[index - 1]
                selected.add(item.get("id", item.get("option_id")))
            else:
                raise ValueError("请回复列表里显示的方案编号。")
    return [
        item.get("id", item.get("option_id"))
        for item in items
        if item.get("id", item.get("option_id")) in selected
    ]


def chat_answer(request: dict, text: str, replies: list[str], model: ModelRunner) -> dict:
    text = text.strip()
    kind, payload = request["kind"], request["payload"]
    if text.rstrip("。！!") in {"结束并保留结果", "结束任务"}:
        value = {"stop": True}
    elif kind == "funnel_assumption":
        value = {"ref": payload["ref"], "snapshot": payload["snapshot"], "action": "confirm"}
        reply = text
        if payload["needs_evidence"]:
            pieces = re.split(r"[；;]", text, maxsplit=2)
            if len(pieces) != 3:
                raise ValueError("请按「确认；依据来源；摘要」或「修改为 新内容；依据来源；摘要」回复。")
            reply, value["source"], value["excerpt"] = pieces
        if reply.strip().rstrip("。！!") != "确认":
            match = re.fullmatch(r"修改为[：:\s]*(.+)", reply.strip(), re.S)
            if not match:
                raise ValueError("请回复「确认」或「修改为 新内容」。")
            value.update(action="edit", statement=match[1].strip())
    elif kind in APPROVAL_QUESTIONS and payload.get("review_count") and text in {"逐条核对", "核对假设"}:
        value = {"action": "review_assumptions", "snapshot": payload["snapshot"]}
    elif kind == "funnel_reopen":
        if text not in {"批准", "拒绝"}:
            raise ValueError("请明确回复批准或拒绝。")
        value = {"approve": text == "批准"}
    elif kind == "condition_attest":
        value = {"snapshot": payload["snapshot"], "confirmor": "", "conditions": []}
        verdicts = {"支持": "supported", "确认": "supported", "反驳": "refuted", "不成立": "refuted"}
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if match := re.fullmatch(r"确认人[：:]\s*(.+)", line):
                value["confirmor"] = match[1].strip()
                continue
            parts = [piece.strip() for piece in re.split(r"[|｜]", line)]
            if len(parts) != 4:
                raise ValueError(
                    "请按「确认人：姓名」加逐条「条件编号 | 支持或反驳 | 来源 | 摘要」的格式回复。"
                )
            ref, verdict, source, excerpt = parts
            if verdict not in verdicts:
                raise ValueError(f"条件 {ref} 的结论只能写「支持」或「反驳」。")
            value["conditions"].append({
                "ref": ref, "verdict": verdicts[verdict], "source": source, "excerpt": excerpt,
            })
    elif kind in APPROVAL_QUESTIONS:
        if text.rstrip("。！!") not in {"确认", "同意", "通过"}:
            raise ValueError("请使用规格或计划下方的确认表单，也可以回复「结束并保留结果」。")
        value = {"approve": True, "snapshot": payload["snapshot"]}
    elif kind in DEVELOPMENT_QUESTIONS:
        questions = payload["questions"]
        options = questions[0].get("options", []) if len(questions) == 1 else []
        number = re.fullmatch(r"(?:我?选(?:择)?\s*)?(\d+)[。！!]?", text) if options else None
        if number:
            index = int(number[1])
            if not 1 <= index <= len(options):
                raise ValueError("请选择对话中列出的编号，或直接描述你的要求。")
            reply = options[index - 1]
            if kind == "design_clarify" and not payload.get("problem_clarification"):
                reply = f"关于「{questions[0]['question']}」，我选择：{reply}"
        elif payload.get("problem_clarification"):
            reply = text.rstrip("。！!")
            if reply in {"继续", "好的", "好", "嗯", "随便"}:
                raise ValueError("请填写具体的首版范围，或选择「采用建议范围并继续」。")
        elif text.rstrip("。！!") == "你决定" and (
            kind != "design_clarify" or any(item.get("options") for item in questions)
        ):
            if kind == "design_clarify":
                reply = "我同意采用默认建议。\n" + "\n".join(
                    f"- {item['question']} {item['default'][:950]}" for item in questions
                )
            else:
                reply = f"采用默认建议。{questions[0]['default']}"
        else:
            reply = text
        value = {"reply": reply[:2400]}
    elif kind == "frame":
        defer = text.rstrip("。！!") in DEFER_FRAME
        source = "\n".join(reply for reply in replies if reply.rstrip("。！!") not in DEFER_FRAME)
        fields = {**payload.get("known", {}), **(frame_notes(source, model) if source else {})}
        missing = [label for key, label in LABELS.items() if key not in fields]
        if missing and not defer:
            raise ValueError(f"可以继续补充{'、'.join(missing)}，也可以回复「先分析」。")
        value = {**UNDECIDED, **fields}
    elif kind in FUNNEL_QUESTIONS or (kind == "select" and payload.get("round") == 2):
        parts = [x.strip() for x in re.split(r"[;；\n]", text) if x.strip()]
        adopt = {"确认", "同意", "通过", "采用推荐", "采纳推荐", "全部采纳"}
        if kind == "funnel_tradeoff":
            value = {"choice": "accept", "choices": {}}
        else:
            head = parts.pop(0).rstrip("。！!") if parts else ""
            many = kind == "funnel_directions"
            if head in adopt:
                picks = payload["recommended_ids"] if many else [payload["recommended_id"]]
            else:
                picks = option_choices(head, payload["options" if many else "rankings"], multiple=many)
            if not 1 <= len(picks) <= (3 if many else 1) or re.search("不要|不选|不考虑", head):
                raise ValueError("请回复明确的编号或采纳推荐。")
            value = {"option_ids": picks} if many else {"option_id": picks[0]}
        notes = []
        for part in parts:
            if part.rstrip("。！!") in adopt:
                continue
            if kind == "funnel_tradeoff" and "=" in part:
                key, pick = part.split("=", 1)
                value["choices"][key.strip()] = pick.strip()
            elif match := re.fullmatch(r"(增加|必需|排除|不要|延期|推迟)[：: ]*(.+)", part):
                field = {"增加": "required_features", "必需": "required_features",
                         "排除": "excluded_features", "不要": "excluded_features"}.get(match[1], "deferred_features")
                value.setdefault(field, []).extend(re.split(r"[、,，]", match[2]))
            else:
                notes.append(part)
        if notes:
            value["custom_decision" if kind == "funnel_tradeoff" else "preferences"] = "；".join(notes)
    elif kind in {"shortlist", "select"}:
        multiple = kind == "shortlist"
        items = payload["options"] if multiple else payload["rankings"]
        choices = option_choices(text, items, multiple=multiple)
        decision = re.split(r"[，。；,;\n]", text, maxsplit=1)[0]
        if re.search(r"不选|不要|不考虑|还是|或者|[？?]", decision) or not 1 <= len(choices) <= (
            3 if multiple else 1
        ):
            hint = "选 1 和 2" if multiple else "选 1"
            raise ValueError(f"我还不能确定你选的是哪个方向，请回复明确的编号，例如「{hint}」。")
        value = {"option_ids": choices} if multiple else {"option_id": choices[0]}
    elif payload["issue"]["kind"] == "value":
        value = {"choice": text}
    else:
        fields = labeled_fields(text)
        verdicts = {"支持": "supported", "反驳": "refuted", "不确定": "inconclusive"}
        verdict = verdicts.get(fields.get("verdict", ""))
        if verdict and fields.get("source") and fields.get("excerpt"):
            value = {"verdict": verdict, "source": fields["source"], "excerpt": fields["excerpt"]}
        elif any(
            phrase in text for phrase in ("暂无材料", "没有材料", "待核查", "不知道", "不清楚")
        ):
            value = {"verdict": "defer"}
        else:
            raise ValueError(
                "如果暂时没有证据，请回复「暂无材料」。有材料时请一并提供结论、来源和摘要。"
            )
    answer = {"request_id": request["id"], "value": value, "reason": text[:2400]}
    validate_answer(request, answer)
    return answer


def structured_reply(answer: dict) -> str:
    value = answer["value"]
    if value == {"stop": True}:
        return "结束并保留结果。"
    if value.get("action") in {"confirm", "edit", "review_assumptions"}:
        return ("修改为 " + value["statement"]) if value.get("statement") else answer["reason"]
    if value.get("action") in {"edit_plan", "recheck_plan", "repair_plan"}:
        return answer["reason"]
    if value.get("action") == "provide_evidence":
        issues = "、".join(value.get("issue_ids") or [value["issue_id"]])
        return f"{issues} · {value['source']} · {value['excerpt']}"
    if "confirmor" in value:
        verdicts = {"supported": "支持", "refuted": "反驳"}
        lines = [f"确认人：{value['confirmor']}"]
        for item in value.get("conditions", []):
            lines.append(
                f"{item['ref']} | {verdicts.get(item['verdict'], item['verdict'])} | "
                f"{item['source']} | {item['excerpt']}"
            )
        return "\n".join(lines)
    if "approve" in value:
        return "批准" if value["approve"] else "拒绝"
    if "reply" in value:
        return value["reply"]
    if "choice" in value:
        return value["choice"]
    if "option_id" in value:
        return f"选择{zh(value['option_id'])}。{answer['reason']}"
    if "option_ids" in value:
        return "选择" + "、".join(map(zh, value["option_ids"]))
    if "verdict" in value:
        return " · ".join(
            filter(
                None,
                (
                    EVIDENCE[value["verdict"]],
                    value.get("source"),
                    value.get("excerpt"),
                ),
            )
        )
    return "\n".join(f"{label}：{value[key]}" for key, label in LABELS.items() if key in value)

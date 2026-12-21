"""Recheck blocking technical findings against the validated implementation design."""
import re

from assignment1 import funnel
from pydantic import BaseModel, ConfigDict, Field

from integration.models import ModelError

REVIEW = "独立审查与遗留问题"
RESULT = "设计修订与复核"


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    number: int
    resolved: bool
    quote: str = Field(max_length=800)
    reason: str = Field(min_length=5, max_length=500)


class Recheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    verdicts: list[Verdict]
    new_blockers: list[str]


def strings(value):
    if isinstance(value, dict):
        yield from strings(list(value.values()))
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def recheck(model, board):
    engineering = board.engineering
    report = board.technical_report
    if not report or not (engineering.design_review_pending or RESULT in report.sections):
        return
    engineering.design_review_pending = True
    report.sections.pop(RESULT, None)
    original = report.sections.get(REVIEW, "")
    issues = re.split(r"(?m)^- (?=\*\*(?:重大|一般)\*\*。)", original)
    if issues[0].strip() or not any(i.startswith("**重大**。") for i in issues):
        return
    findings = dict(enumerate(issues[1:], 1))
    design = engineering.design.model_dump(exclude={"decision_context", "requirements", "assumptions"})
    sources = list(strings(design))

    def validate(result):
        if sorted(v.number for v in result.verdicts) != list(findings):
            raise ValueError("必须按编号逐项复核，不可重复或遗漏。")
        for v in result.verdicts:
            if v.resolved and (len(v.quote) < 8 or not any(v.quote in s for s in sources)):
                raise ValueError(f"第{v.number}项必须逐字引用新版设计中单个字段的连续原文，至少8字符。")
        if funnel.state(board):
            funnel.validate_text(board, [(RESULT, render(result))])

    def render(result):
        lines = ["上一节为初审记录。以下复核依据为最新实施设计，与旧稿冲突处以修订后的设计原文为准。"]
        for v in result.verdicts:
            status = "已解决" if v.resolved else "待处理"
            lines.append(f"- 第{v.number}项（{status}）{v.reason}")
            if v.resolved:
                lines.append(f"  - 设计原文「{v.quote}」")
        lines.extend(f"- 新增重大问题 {item}" for item in result.new_blockers)
        return "\n".join(lines)

    try:
        result = model.run("report_recheck", "devil", {"初审问题": {str(k): v for k, v in findings.items()},
                                                      "新版设计": design}, Recheck, validate)
        validate(result)
    except (ModelError, ValueError):
        report.sections[RESULT] = "复核未取得有效结论，保留原审查风险，需人工复核。"
        return
    report.sections[RESULT] = render(result)
    for blocker in result.new_blockers:
        report.sections[REVIEW] += "\n\n- **重大**。复核新增 " + " ".join(blocker.split())
    engineering.design_review_pending = bool(result.new_blockers) or any(
        not v.resolved and findings[v.number].startswith("**重大**。") for v in result.verdicts
    )

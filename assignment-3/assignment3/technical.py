from __future__ import annotations

import re
from typing import Annotated, ClassVar, Literal

from assignment1 import funnel, scope_repair
from assignment1.scope_contract import (
    clause_present,
    ruling_clauses,
    validate_ruling_requirements,
    validate_ruling_text,
)
from assignment1.traceability import approved_rulings
from pydantic import Field, StringConstraints, field_validator

from integration.models import ModelError, ModelRunner
from integration.planning import Reference, SpecRequirement, VerificationCase, weak_acceptance
from integration.schemas import Blackboard, Record, TechnicalReport, Text, digest
from integration.storage import BudgetLimit

Section = Annotated[str, StringConstraints(strip_whitespace=True, min_length=160, max_length=4800)]

SCOPE = {
    "目标、角色与版本范围": "描述业务问题、角色与权限边界、首版与后续范围，以及可衡量的目标。",
    "关键流程与业务规则": "至少写一条完整主流程及异常路径，明确状态、进入条件、操作者、失败与补偿。",
}
ARCHITECTURE = {
    "系统架构与技术选型": "明确部署边界、模块职责和调用关系。给出技术选型理由、备选方案和取舍。可用 Mermaid。",
    "数据模型与状态流转": "逐表列字段、类型、主外键、唯一约束和索引。描述核心状态转换、历史快照与事务边界。",
    "接口与集成契约": "列出关键接口的方法、路径、角色、请求字段、响应、错误码和幂等规则。给出一个请求与响应示例。",
    "安全、并发与故障处理": "落实权限校验、数据保护、并发控制、重试、超时和失败恢复。说明如何避免重复写入。",
}
DELIVERY = {
    "工程组织与部署": "建议目录、环境配置、部署拓扑、数据库迁移、日志监控、备份恢复与回滚，给出可执行的操作顺序。",
    "开发阶段与交付验收": "按依赖顺序拆分任务，每阶段给出可交付物和完成条件。时间或人力以建议估算表达。",
    "风险、待核查事项与替代方案": "按影响排序，写明验证动作、启用条件、负责人角色和验证失败时的替代做法。",
}


class Chapters(Record):
    directory: ClassVar[dict[str, str]] = DELIVERY
    sections: dict[str, Section]

    @field_validator("sections", mode="before")
    @classmethod
    def keep_report_chapters(cls, sections):
        if isinstance(sections, dict):
            return {key: value for key, value in sections.items() if key in cls.directory}
        return sections


class Chapter(Record):
    content: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=160, max_length=12_000)
    ]


class Assumption(Record):
    topic: Text
    recommendation: Text
    rationale: Text
    verify: Text
    alternative: Text


class Requirement(Record):
    id: Reference
    priority: Literal["必须", "建议", "可选"]
    actor: Text
    behavior: Text
    acceptance: Text


class Scope(Chapters):
    directory: ClassVar[dict[str, str]] = SCOPE
    assumptions: list[Assumption] = Field(min_length=1, max_length=10)
    requirements: list[Requirement] = Field(min_length=1, max_length=32)


class TestCase(Record):
    requirements: list[Reference] = Field(min_length=1)
    scenario: Text
    action: Text
    expected: Text


class Delivery(Record):
    tests: list[TestCase] = Field(min_length=1)


class CompactReport(Record):
    architecture: dict[str, Section]
    plan: Chapters
    delivery: Delivery


class Finding(Record):
    severity: Literal["重大", "一般"]
    issue: Text
    fix: Text


class Review(Record):
    findings: list[Finding] = Field(max_length=8)


def require_sections(part: Chapters, expected: dict[str, str]) -> None:
    missing = [key for key in expected if key not in part.sections]
    if missing:
        raise ValueError("缺少必填章节：" + "、".join(missing) + "。")


def validate_scope(part: Scope) -> None:
    require_sections(part, SCOPE)
    if len({row.id for row in part.requirements}) != len(part.requirements):
        raise ValueError("需求编号不得重复。")
    if not any(row.priority == "必须" for row in part.requirements):
        raise ValueError("请明确首版必须实现的需求。")


def validate_delivery(part: Delivery, requirements: list[Requirement]) -> None:
    for case in part.tests:
        if weak_acceptance(case.expected):
            raise ValueError("测试预期需给出可检查的状态或返回内容")
    referenced = {key for case in part.tests for key in case.requirements}
    available = {item.id for item in requirements}
    required = {item.id for item in requirements if item.priority == "必须"}
    if referenced - available:
        raise ValueError("测试引用了未知需求：" + "、".join(sorted(referenced - available)))
    if required - referenced:
        raise ValueError("以下必须需求缺少测试：" + "、".join(sorted(required - referenced)))
    if len(part.tests) > 18:
        selected = set()
        uncovered = required.copy()
        for index, case in enumerate(part.tests):
            if uncovered.intersection(case.requirements):
                selected.add(index)
                uncovered.difference_update(case.requirements)
        for index in range(len(part.tests)):
            if len(selected) >= 18:
                break
            selected.add(index)
        part.tests = [part.tests[index] for index in sorted(selected)]


_GWT_LABEL_EN = re.compile(r"(?:Given|When|Then)\s*[:：]?\s*", re.I)
_GWT_LABEL_ZH = re.compile(r"(?:给定|当|则|那么)\s*[:：]?\s*")
_GWT_ORDER_EN = ({"given"}, {"when"}, {"then"})
_GWT_ORDER_ZH = ({"给定"}, {"当"}, {"则", "那么"})
_GWT_TRIM = " \t\r\n，,；;。、:："
_GWT_PUNCT = "，,；;。、\n"


def _gwt_parts(text: str, pattern, order, chinese: bool = False) -> tuple[str, str, str] | None:
    matches = list(pattern.finditer(text))
    if chinese:
        # A bare Chinese "当" also appears inside words such as 当前/当时; only a label
        # following a Chinese separator (or the start of the text) counts.
        matches = [m for m in matches if m.start() == 0 or text[m.start() - 1] in _GWT_PUNCT]
    if len(matches) != 3:
        return None
    labels = [match.group(0).rstrip(_GWT_TRIM).lower() for match in matches]
    if any(label not in group for label, group in zip(labels, order)):
        return None
    if text[: matches[0].start()].strip(_GWT_TRIM):
        return None
    parts = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        parts.append(text[match.end():end].strip(_GWT_TRIM))
    if not all(parts):
        return None
    return parts[0], parts[1], parts[2]


def split_acceptance(text: str) -> tuple[str, str, str] | None:
    """Split a three-part acceptance sentence into (given, when, then).

    Besides the canonical ``Given A When B Then C`` form, real model output also uses
    Chinese punctuation (``Given A，When B，Then C``) or Chinese labels. Anything that is
    not an unambiguous three-part scenario returns None: the repair path must never
    infer a missing outcome from an approved acceptance text.
    """
    return (_gwt_parts(text, _GWT_LABEL_EN, _GWT_ORDER_EN)
            or _gwt_parts(text, _GWT_LABEL_ZH, _GWT_ORDER_ZH, chinese=True))


def context(board: Blackboard) -> dict:
    result = {
        "用户原始想法": board.idea,
        **board.design_reference_context(),
        "用户提供的补充背景": (
            board.frame_hints.model_dump(exclude_none=True) if board.frame_hints else {}
        ),
        "澄清问题与建议默认值": [
            item.model_dump(exclude_defaults=True) for item in board.design_questions
        ],
        "用户实际回复": [
            item.value["reply"] for item in board.decisions if item.kind == "design_clarify"
        ],
    }
    if board.proposal:
        result["已评审选定的建设方案"] = board.proposal.model_dump()
    if board.engineering and board.engineering.requirements:
        result["已确认需求规格"] = board.engineering.requirements.model_dump()
    return result


def build_report(model: ModelRunner, board: Blackboard) -> tuple[TechnicalReport, bool]:
    source = context(board)
    f = funnel.state(board)
    repair = f and model.config.max_scope_repairs
    if f:
        source.pop("已评审选定的建设方案", None)
        source["用户原始想法"] = funnel.clean_text(board, board.idea) or funnel.context(board)["title"]
        source["范围规则"] = "按已确认需求编号组织能力。延期和排除项不得生成模块、接口或交付任务。"

    rulings = approved_rulings(board)
    bindings = {ref: {row.requirement_id for row in board.deliberation.trace.links if ref in row.source_ids}
                for ref in rulings}
    if rulings:
        source["必须落实的重大裁决"] = {
            ref: {"裁决": choice, "需求编号": sorted(bindings[ref])} for ref, choice in rulings.items()
        }
        source["裁决写入规则"] = "照录已确认需求编号。裁决触发、行为和退路必须保留在需求、验收与测试结果。"

    def check_ruling_text(surfaces: dict[str, str]) -> None:
        for ref, choice in rulings.items():
            validate_ruling_text(ref, choice, surfaces.items())

    model.store.set_stage(model.run_id, "report_scope")

    def check_scope(part):
        validate_scope(part)
        if board.engineering and board.engineering.requirements:
            baseline = board.engineering.requirements.requirements
            expected = {item.id for item in baseline}
            if {item.id for item in part.requirements} != expected:
                raise ValueError("报告需求编号必须与已确认的需求基线一致。")
            by_id = {r.id: r for r in baseline}
            levels = {"Must": "必须", "Should": "建议", "Could": "可选"}
            for row in part.requirements:
                confirmed = by_id[row.id]
                if (row.behavior, row.acceptance, row.priority) != (
                    confirmed.description, confirmed.acceptance, levels[confirmed.priority]
                ):
                    raise ValueError(f"{row.id} 未保留已确认需求、验收条件或优先级")
        check_ruling_text(part.sections | {item.id: f"{item.behavior}。{item.acceptance}"
                                         for item in part.requirements})
        for ref, choice in rulings.items():
            validate_ruling_requirements(ref, choice, (
                SpecRequirement(id=item.id, priority="Must", description=item.behavior, acceptance=item.acceptance)
                for item in part.requirements if item.id in bindings[ref] and item.priority == "必须"
            ))

    scope = model.run("report_scope", "pm", {"输入": source, "目录": SCOPE}, Scope,
                      None if repair else check_scope)
    if repair:
        for title in SCOPE:
            if title not in scope.sections:
                patch = scope_repair.request(model, board, "technical_report", {
                    "chapter": title, "instruction": SCOPE[title],
                    "features": dict(f.baseline.required_features),
                    "偏好": f.user_preferences,
                    "返回": "只在 content 中填写缺少章节的正文，160 至 4800 字。",
                }, scope_repair.ChapterPatch)
                if not patch or len(patch.content) > 4800:
                    raise scope_repair.ScopeViolation(f"缺少必填章节：{title}。")
                scope.sections[title] = patch.content
        scope_repair.report_sections(model, board, scope.sections)
        actors = {r.id: r.actor for r in scope.requirements if not funnel.restricted(board, r.actor)}
        rows = [Requirement(id=r.id, actor=actors.get(r.id, "用户"), behavior=r.description,
                            priority={"Must": "必须", "Should": "建议", "Could": "可选"}[r.priority], acceptance=r.acceptance)
                for r in board.engineering.requirements.requirements]
        if rows != scope.requirements:
            f.repairs.append({"stage": "report_scope", "action": "restore_signed"})
            scope.requirements = rows
        try:
            check_scope(scope)
        except ValueError as exc:
            raise scope_repair.ScopeViolation(str(exc)) from exc
    model.store.set_stage(model.run_id, "report_architecture")
    architecture = {}
    compact = None
    if f and board.deliberation.selected_tier == "direct":
        def validate_compact(part):
            if set(part.architecture) != set(ARCHITECTURE):
                raise ValueError("请按架构目录逐章返回")
            check_ruling_text(part.architecture)
            require_sections(part.plan, DELIVERY)
            check_ruling_text(part.plan.sections)
            validate_delivery(part.delivery, scope.requirements)

        compact = model.run(
            "report_delivery", "tech",
            {"已定需求": scope.model_dump(), "架构目录": ARCHITECTURE, "目录": DELIVERY,
             "必须落实的重大裁决": source.get("必须落实的重大裁决", {})},
            CompactReport, validate_compact,
        )
        architecture = compact.architecture
        scope_repair.report_sections(model, board, architecture)
        check_ruling_text(architecture)
    for title, instruction in (() if compact else ARCHITECTURE.items()):
        chapter = model.run(
            "report_architecture",
            "tech",
            {
                "已定需求": scope.model_dump(),
                "已有架构章节": architecture,
                "当前章节": title,
                "章节要求": instruction,
                **({"必须落实的重大裁决": source["必须落实的重大裁决"]} if rulings else {}),
            },
            Chapter,
            lambda part, name=title: check_ruling_text({name: part.content}),
        )
        section = {title: chapter.content}
        scope_repair.report_sections(model, board, section, maximum=12000)
        check_ruling_text(section)
        architecture.update(section)
    model.store.set_stage(model.run_id, "report_delivery")
    def check_plan(part: Chapters) -> None:
        require_sections(part, DELIVERY)
        check_ruling_text(part.sections)

    plan = compact.plan if compact else model.run(
        "report_delivery",
        "user",
        {"已定需求": scope.model_dump(), "架构": architecture, "目录": DELIVERY,
         **({"必须落实的重大裁决": source["必须落实的重大裁决"]} if rulings else {})},
        Chapters,
        check_plan,
    )
    scope_repair.report_sections(model, board, plan.sections)
    model.store.set_stage(model.run_id, "report_tests")
    def check_tests(part: Delivery) -> None:
        validate_delivery(part, scope.requirements)
        check_ruling_text({f"测试 {index}": f"{item.scenario}。{item.action}。{item.expected}"
                           for index, item in enumerate(part.tests, 1)})
        for ref, choice in rulings.items():
            expected = [item.expected for item in part.tests if bindings[ref].intersection(item.requirements)]
            for clause in ruling_clauses(choice):
                if not any(clause_present(clause, text) for text in expected):
                    raise ValueError(f"裁决 {ref} 的条款「{clause}」缺少对应测试预期。")

    # Only the repair path needs the cache-side business check; keeping the regular
    # call signature unchanged avoids breaking existing runner doubles.
    run_kwargs = {"cache_validate": check_tests} if repair else {}
    delivery = compact.delivery if compact else model.run(
        "report_tests",
        "user",
        {"需求": [item.model_dump() for item in scope.requirements], "架构": architecture,
         **({"必须落实的重大裁决": source["必须落实的重大裁决"]} if rulings else {})},
        Delivery,
        None if repair else check_tests,
        **run_kwargs,
    )
    if compact and not repair:
        check_tests(delivery)
    if repair:
        original_tests = delivery.model_dump()
        allowed = {row.id for row in scope.requirements}
        for case in delivery.tests:
            case.requirements = [key for key in case.requirements if key in allowed]
        delivery.tests = [case for case in delivery.tests if case.requirements and not funnel.restricted(
            board, "。".join([case.scenario, case.action, case.expected]))]
        covered = {key for case in delivery.tests for key in case.requirements}
        for row in scope.requirements:
            if row.id in covered:
                continue
            # An approved scenario can be copied verbatim. Never infer missing outcomes.
            parts = split_acceptance(row.acceptance)
            if parts:
                delivery.tests.append(TestCase(requirements=[row.id], scenario=parts[0],
                                              action=parts[1], expected=parts[2]))
        if delivery.model_dump() != original_tests:
            f.repairs.append({"stage": "report_tests", "action": "restore_signed"})
        try:
            check_tests(delivery)
        except ValueError as exc:
            raise scope_repair.ScopeViolation(str(exc)) from exc
    model.store.set_stage(model.run_id, "report_review")
    review_error = None
    try:
        review = model.run(
            "report_review",
            "devil",
            {
                "用户想法": board.idea,
                "需求": scope.model_dump(),
                "架构": architecture,
                "实施与测试": {"计划": plan.model_dump(), "测试": delivery.model_dump()},
            },
            Review,
        )
    except (ModelError, BudgetLimit) as exc:
        if f and isinstance(exc, BudgetLimit):
            raise
        review_error = str(exc)
        review = Review(findings=[])

    sections = {key: scope.sections[key] for key in SCOPE}
    sections["默认设计决策与待验证假设"] = "\n\n".join(
        f"- **{item.topic}**。建议采用 {item.recommendation}。"
        f"依据是 {item.rationale}。验证方式为 {item.verify}。备选方案为 {item.alternative}。"
        for item in scope.assumptions
    )
    sections["详细需求与验收标准"] = "\n\n".join(
        f"- **{item.id} · {item.priority} · {item.actor}**。{item.behavior}\n"
        f"  - 验收标准：{item.acceptance}"
        for item in scope.requirements
    )
    sections.update(architecture)
    sections.update((key, plan.sections[key]) for key in DELIVERY)
    sections["需求与测试追踪"] = "\n\n".join(
        f"- **测试 {index:02} · {'、'.join(case.requirements)}**。{case.scenario}\n"
        f"  - 操作：{case.action}\n  - 预期：{case.expected}"
        for index, case in enumerate(delivery.tests, 1)
    )
    sections["独立审查与遗留问题"] = (
        f"独立审查尚未完成。{review_error}"
        if review_error
        else "\n\n".join(
            f"- **{item.severity}**。{item.issue}\n  - 建议修正：{item.fix}"
            for item in review.findings
        )
        or "本轮静态审查未报告问题。请在实现后执行上面的验收测试。"
    )
    if repair:
        for title in ("默认设计决策与待验证假设", "独立审查与遗留问题"):
            if funnel.restricted(board, sections[title]):
                # Keep the review finding auditable without turning a suggestion into a V1 task.
                funnel.record_issue(board, "technical_report", "OUT_OF_SCOPE_NOTE",
                                    sections[title], severity="note", path=title, action="isolate")
                sections[title] = "本节含非首版建议，已隔离到范围校验记录，不作为开发依据。"
    cases = {}
    for case in delivery.tests:
        for ref in case.requirements:
            key = "RT-" + digest([ref, case.scenario, case.action, case.expected])[:20]
            cases[key] = VerificationCase(id=key, acceptance_id="AC-" + ref, given=case.scenario,
                                          when=case.action, then=case.expected)
    model.store.set_stage(model.run_id, "technical_report")
    return (
        TechnicalReport(model=model.config.model, sections=sections, test_cases=list(cases.values())),
        review_error is not None or any(item.severity == "重大" for item in review.findings),
    )

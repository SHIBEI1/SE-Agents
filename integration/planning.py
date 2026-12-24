from __future__ import annotations

import hashlib
import html
import json
import re
from decimal import Decimal
from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal

from orchestrator.quality_checks import metrics, validate_review
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from integration.secret_guard import protected_export

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
Reference = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,39}$")]
TaskStatus = Literal["pending", "ready", "running", "review", "blocked", "done", "failed"]
STATUS_NAMES = {
    "pending": "等待依赖", "ready": "可启动", "running": "执行中", "review": "待验收",
    "blocked": "阻塞", "done": "已验收", "failed": "执行失败",
}


class PlanningRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")


def optional_list():
    # Preserve fingerprints for persisted records predating these fields.
    return Field(default_factory=list, exclude_if=lambda value: not value)


class SpecRequirement(PlanningRecord):
    id: Reference
    description: Line
    priority: Literal["Must", "Should", "Could"]
    acceptance: Line
    verification_gaps: list[Line] = optional_list()

    @property
    def acceptance_id(self):
        return "AC-" + self.id


class DesignModule(PlanningRecord):
    id: Reference
    name: Line
    responsibility: Line
    requirement_ids: list[Reference] = Field(min_length=1)


class DesignInterface(PlanningRecord):
    id: Reference
    name: Line
    source_module: Reference
    target_module: Reference | None = None
    contract: Line


class DataEntity(PlanningRecord):
    id: Reference
    name: Line
    module_id: Reference
    fields: list[Line] = Field(min_length=1)


class BusinessFlow(PlanningRecord):
    id: Reference
    requirement_id: Reference
    module_ids: list[Reference] = Field(min_length=1)
    interface_ids: list[Reference] = optional_list()
    entity_ids: list[Reference] = optional_list()
    steps: list[Line] = Field(min_length=1)


class SpecificationDecisionContext(PlanningRecord):
    option_id: str
    option_version: int
    execution_status: Literal["ready", "conditional"]
    user_requirements: dict[str, str]
    inferred_requirements: dict[str, str]
    inference_reasons: dict[str, str]
    hard_constraints: dict[str, str]
    decision_ids: list[str]
    accepted_risks: dict[str, str]
    verification_conditions: dict[str, str]


class DesignSpecification(PlanningRecord):
    scope_hash: str = Field(default="", exclude_if=lambda v: not v)
    title: Line
    overview: Line
    requirements: list[SpecRequirement] = Field(min_length=1, max_length=32)
    modules: list[DesignModule] = Field(min_length=1, max_length=24)
    interfaces: list[DesignInterface] = Field(default_factory=list, max_length=48)
    entities: list[DataEntity] = optional_list()
    flows: list[BusinessFlow] = optional_list()
    constraints: list[Line] = Field(default_factory=list, max_length=16)
    assumptions: list[Line] = Field(default_factory=list, max_length=16)
    decision_context: SpecificationDecisionContext | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )


class VerificationCase(PlanningRecord):
    id: Reference
    acceptance_id: Line
    given: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4800)]
    when: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4800)]
    then: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4800)]


class DevelopmentTask(PlanningRecord):
    id: Reference
    title: Line
    kind: Literal["code", "test", "doc", "research", "human"]
    owner: Line
    requirement_ids: list[Reference] = Field(min_length=1)
    module_ids: list[Reference] = Field(min_length=1)
    acceptance_ids: list[Line] = optional_list()
    test_cases: list[VerificationCase] = optional_list()
    depends_on: list[Reference] = Field(default_factory=list)
    deliverables: list[Line] = Field(min_length=1, max_length=8)
    done_criteria: list[Line] = Field(min_length=1, max_length=16)
    estimate_hours: float = Field(gt=0, le=16, allow_inf_nan=False)
    priority: Literal["Must", "Should", "Could"]


class DevelopmentPlan(PlanningRecord):
    scope_hash: str = Field(default="", exclude_if=lambda v: not v)
    tasks: list[DevelopmentTask] = Field(min_length=1, max_length=48)
    rationale: Line


class PlanEdit(PlanningRecord):
    task_id: Reference
    depends_on: list[Reference]
    estimate_hours: float = Field(gt=0, le=16, allow_inf_nan=False)
    max_parallel: int = Field(strict=True, ge=1, le=4)
    done_criteria: list[Line] | None = Field(default=None, min_length=1, max_length=16)


class PlanFinding(PlanningRecord):
    task_id: Reference | None = None
    severity: Literal["major", "minor"]
    issue: Line
    upstream_conflict: bool = Field(default=False, exclude_if=lambda value: not value)


def quality_metrics(plan, spec):
    return metrics({
        "requirement_ids": [r.id for r in spec.requirements if r.priority == "Must"],
        "tasks": [{"id": t.id, "name": t.title, "type": t.kind,
                   "requirements": t.requirement_ids, "outputs": t.deliverables,
                   "acceptance": t.done_criteria} for t in plan.tasks],
    })


class Dimension(PlanningRecord):
    score: int = Field(strict=True, ge=0, le=100)
    issues: list[Line]


class PlanReview(PlanningRecord):
    score: int | None = Field(default=None, strict=True, ge=0, le=100, exclude_if=lambda v: v is None)
    dimensions: dict[str, Dimension] = Field(default_factory=dict, exclude_if=lambda v: not v)

    @model_validator(mode="before")
    @classmethod
    def normalize_dimension_name(cls, value):
        # Accept only an unambiguous alias. Conflicting scores remain invalid.
        if isinstance(value, dict) and "score_dimensions" in value and "dimensions" not in value:
            value = value.copy()
            value["dimensions"] = value.pop("score_dimensions")
        return value

    def check_quality(self, facts, *, legacy_mock=False):
        if legacy_mock and self.score is None and not self.dimensions:
            return
        validate_review(self.model_dump())
        if self.score < 90 or facts["missing_implementation"] or facts["missing_verification"]:
            if not any(f.severity == "major" for f in self.findings):
                issue = f"五维评审 {self.score} 分，需达到 90 分并覆盖所有必需需求。"
                self.findings.insert(0, PlanFinding(severity="major", issue=issue))
                self.findings = self.findings[:16]

    findings: list[PlanFinding] = Field(default_factory=list, max_length=16)


class RequirementRepair(PlanningRecord):
    id: Reference
    quote: Line
    description: Line | None = None
    acceptance: Line


class TaskRepair(PlanningRecord):
    test_cases: list[VerificationCase] = Field(default_factory=list, max_length=32)
    id: Reference
    title: Line | None = None
    done_criteria: list[Line] = Field(min_length=1, max_length=16)
    depends_on: list[Reference] | None = None

    @field_validator("test_cases", mode="before")
    @classmethod
    def omitted_cases(cls, value):
        return [] if value is None else value

    def apply_to(self, task: DevelopmentTask) -> DevelopmentTask:
        if self.id != task.id:
            raise ValueError("修复任务编号不匹配")
        unique(self.test_cases, "补丁测试用例")
        cases = {case.id: case for case in task.test_cases}
        for case in self.test_cases:
            if case.id in cases and cases[case.id].acceptance_id != case.acceptance_id:
                raise ValueError(f"{case.id} 不可改绑验收编号")
            cases[case.id] = case
        update = self.model_dump(exclude={"id", "test_cases"}, exclude_none=True)
        return task.model_copy(deep=True, update={**update, "test_cases": list(cases.values())})


class ReportRepair(PlanningRecord):
    section: Line
    before: Line
    after: Line


class PlanRepair(PlanningRecord):
    summary: Line
    requirements: list[RequirementRepair] = Field(default_factory=list, max_length=8)
    tasks: list[TaskRepair] = Field(default_factory=list, max_length=16)
    report_edits: list[ReportRepair] = Field(default_factory=list, max_length=16)


class TaskFile(PlanningRecord):
    path: Line
    content: Annotated[str, StringConstraints(min_length=1, max_length=40000)]


class TaskOutput(PlanningRecord):
    summary: Line
    files: list[TaskFile] = Field(default_factory=list, max_length=8)
    evidence: list[Line] = Field(min_length=1, max_length=8)


class TaskAssessment(PlanningRecord):
    findings: list[Line] = Field(default_factory=list, max_length=8)


class TaskProgress(PlanningRecord):
    sha256: dict[str, str] = Field(default_factory=dict, exclude_if=lambda v: not v)
    status: TaskStatus = "pending"
    attempts: int = 0
    evidence: str = ""
    reason: str = ""
    output: TaskOutput | None = None
    review_findings: list[str] = Field(default_factory=list)


class TaskEvent(PlanningRecord):
    sequence: int
    task_id: str
    action: str
    from_status: str
    to_status: str
    actor: str
    reason: str
    timestamp: float
    plan_hash: str


class ScheduledTask(PlanningRecord):
    task_id: str
    batch: int
    earliest_start: float
    earliest_finish: float
    critical: bool
    planned_start: float | None = None
    planned_finish: float | None = None


class Engineering(PlanningRecord):
    source_text: str = ""
    requirements: DesignSpecification | None = None
    requirements_approval: str | None = None
    design: DesignSpecification | None = None
    design_approval: str | None = None
    plan: DevelopmentPlan | None = None
    plan_review: PlanReview | None = None
    plan_approval: str | None = None
    tasks: dict[str, TaskProgress] = Field(default_factory=dict)
    events: list[TaskEvent] = Field(default_factory=list)
    feedback: list[str] = Field(default_factory=list)
    max_parallel: int = Field(default=2, ge=1, le=4)
    plan_revisions: int = 0
    plan_repair_snapshot: str | None = Field(default=None, exclude_if=lambda value: value is None)
    plan_repair_feedback: str = Field(default="", exclude_if=lambda value: not value)
    design_review_pending: bool = False
    schedule_rows: list[ScheduledTask] = Field(default_factory=list)


def fingerprint(value: BaseModel) -> str:
    return hashlib.sha256(
        json.dumps(value.model_dump(), ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def unique(items, label):
    ids = [item.id for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{label}编号重复。")
    return set(ids)


def weak_acceptance(text, description=""):
    value = re.sub(r"[\W_]", "", text).lower()
    if re.match(r"given\b", text, re.I) and not re.fullmatch(
        r"given\b.+?\bwhen\b.+?\bthen\b.+", text, re.I | re.S
    ):
        return True
    if text.startswith(("验证缺口", "待确认", "待补充")):
        return True
    outcome = re.split(r"\bthen\b|则应|那么", text, flags=re.I)
    if len(outcome) > 1:
        return weak_acceptance(outcome[-1])
    return not value or value == re.sub(r"[\W_]", "", description).lower() or bool(re.fullmatch(
        r"(?:暂无|同需求|符合要求|达到预期|按预期工作|能够使用|可用|na|none|显示失败原因|可查看操作结果|与预期一致|待定|todo|tbd|同上|待补充|正常|成功|通过|符合预期|(?:系统)?(?:可以|能够|能)?正常运行|"
        r"(?:用户)?完成.*后(?:可以|可|能)?查看(?:操作)?结果(?:失败时显示失败原因)?|"
        r"(?:操作)?失败时?(?:能够|可以|可|能)?显示失败原因|执行.*核对返回结果与样例数据一致)", value
    ))


_LIMIT = re.compile(
    r"([\u4e00-\u9fffA-Za-z]{2,20}?)(不得超过|不超过|至多|最多|≤|<=|至少|不少于|≥|>=|上限为?|下限为?)"
    r"\s*(\d+(?:\.\d+)?)\s*(毫秒|分钟|小时|秒|天|周|人|个|次|条|件|MB|KB|GB|ms|s)", re.I
)


def compare_bounds(sections):
    units = {
        "ms": ("时间", 1), "毫秒": ("时间", 1), "秒": ("时间", 1000), "s": ("时间", 1000),
        "分钟": ("时间", 60000), "小时": ("时间", 3600000), "天": ("时间", 86400000),
        "周": ("时间", 604800000), "kb": ("容量", 1), "mb": ("容量", 1024), "gb": ("容量", 1048576),
    }
    bounds = {}
    for text in sections:
        for subject, op, amount, unit in _LIMIT.findall(text):
            subject = re.sub(r"^(?:系统|要求|规定|限制|每个|单个|必须|支持)+", "", subject)
            dimension, scale = units.get(unit.lower(), (unit, 1))
            lower = op in {"至少", "不少于", "≥", ">=", "下限", "下限为"}
            value = Decimal(amount) * scale
            pair = bounds.setdefault((subject, dimension), {})
            if lower in pair and value != pair[lower]:
                raise ValueError(f"{subject} 的限制在不同章节不一致")
            pair[lower] = value
            if len(pair) == 2 and pair[True] > pair[False]:
                raise ValueError(f"{subject} 上下限冲突")


def validate_limits(spec):
    rules = list(spec.constraints)
    if spec.decision_context:
        rules.extend(spec.decision_context.hard_constraints.values())
    sections = [spec.overview, *rules, *(r.description + "。" + r.acceptance for r in spec.requirements),
                *(m.responsibility for m in spec.modules), *(i.contract for i in spec.interfaces),
                *(step for f in spec.flows for step in f.steps)]
    compare_bounds(sections)
    # Only unqualified policy clauses with the same actor and action are comparable.
    permissions = {}
    for section in sections:
        for clause in re.split(r"[。；;\n]", section):
            match = re.fullmatch(
                r"(?:首版|系统)?(游客|访客|未登录用户|普通用户|管理员|匿名用户|用户)?"
                r"(允许|禁止|不得|不允许|不支持|支持|可以|不可)([\w]{2,32})", clause.strip()
            )
            if match:
                actor, mode, action = match.groups()
                key = (actor, action)
                allowed = mode in {"允许", "支持", "可以"}
                if permissions.setdefault(key, allowed) != allowed:
                    raise ValueError(f"{actor or '系统'}对「{action}」的权限或范围描述冲突")


def flow_dependencies(spec: DesignSpecification, flow: BusinessFlow):
    """Yield every module implied by explicit references, in declaration order."""
    for api in spec.interfaces:
        if api.id in flow.interface_ids:
            yield api.source_module, f"接口端点 {api.id}"
            if api.target_module is not None:
                yield api.target_module, f"接口端点 {api.id}"
    for entity in spec.entities:
        if entity.id in flow.entity_ids:
            yield entity.module_id, f"实体所属模块 {entity.id}"


def missing_flow_modules(spec: DesignSpecification) -> dict[str, list[str]]:
    """Infer only existing modules. Do not guess between multiple requirement owners."""
    for group in (spec.modules, spec.interfaces, spec.entities, spec.flows):
        if len({item.id for item in group}) != len(group):
            return {}
    modules = {m.id for m in spec.modules}
    additions = {}
    for flow in spec.flows:
        used = set(flow.module_ids)
        required = dict.fromkeys(m for m, _ in flow_dependencies(spec, flow) if m in modules)
        owners = [m.id for m in spec.modules if flow.requirement_id in m.requirement_ids]
        if len(owners) == 1:
            required[owners[0]] = None
        if missing := [m for m in required if m not in used]:
            additions[flow.id] = missing
    return additions


def validate_spec(spec: DesignSpecification) -> None:
    requirements = unique(spec.requirements, "需求")
    modules = unique(spec.modules, "模块")
    interfaces = unique(spec.interfaces, "接口")
    entities = unique(spec.entities, "实体")
    # Legacy IDs are unique within a type. Every reference has a typed target.
    unique(spec.flows, "流程")
    covered = set()
    for module in spec.modules:
        if len(set(module.requirement_ids)) != len(module.requirement_ids):
            raise ValueError(f"{module.id} 的需求引用重复")
        if set(module.requirement_ids) - requirements:
            raise ValueError(f"{module.id} 引用了不存在的需求。")
        covered.update(module.requirement_ids)
    required = {item.id for item in spec.requirements if item.priority == "Must"}
    if required - covered:
        raise ValueError(f"必需需求缺少模块承接：{sorted(required - covered)}")
    for interface in spec.interfaces:
        if interface.source_module not in modules or (
            interface.target_module is not None and interface.target_module not in modules
        ):
            raise ValueError(f"{interface.id} 的接口端点模块不存在。")

    for item in spec.requirements:
        if item.priority == "Must" and weak_acceptance(item.acceptance, item.description):
            raise ValueError(f"{item.id} 的验收标准需要实际可检查的结果，请补充前提、操作和可观察结果。")
    validate_limits(spec)
    for entity in spec.entities:
        if entity.module_id not in modules:
            raise ValueError(f"{entity.id} 所属模块不存在")
    for flow in spec.flows:
        if any(len(ids) != len(set(ids)) for ids in (flow.module_ids, flow.entity_ids, flow.interface_ids)):
            raise ValueError(f"{flow.id} 存在重复引用")
        used = set(flow.module_ids)
        if (used - modules or set(flow.interface_ids) - interfaces or set(flow.entity_ids) - entities
                or not any(flow.requirement_id in m.requirement_ids and m.id in used for m in spec.modules)):
            raise ValueError(f"{flow.id} 流程引用不存在或与需求无关")
        for module, reference in flow_dependencies(spec, flow):
            if module not in used:
                raise ValueError(f"{flow.id} 未覆盖{reference}")


def validate_baseline(baseline, design):
    validate_spec(design)
    if baseline and (baseline.requirements != design.requirements
                     or set(baseline.constraints) - set(design.constraints)
                     or baseline.decision_context != design.decision_context):
        raise ValueError("设计规格与已确认需求、约束或决策版本不一致")


def validate_unique_outputs(plan: DevelopmentPlan) -> None:
    """Every deliverable must have exactly one owning task.

    The task_decompose prompt already forbids sharing a file, but models still assign a
    common entry point (e.g. index.html) to several tasks. The orchestrator contract only
    checks this at handoff, when the plan is already signed; check it while the model can
    still repair its output and invalidate a stale cached plan.
    """
    owners: dict[str, str] = {}
    for task in plan.tasks:
        for path in task.deliverables:
            if path in owners:
                raise ValueError(
                    f"产物 {path} 同时属于 {owners[path]} 和 {task.id}，每个产物只能有一个负责人。"
                    f"请只由 {owners[path]} 交付 {path}，{task.id} 改用独立文件路径，"
                    f"并在 depends_on 中依赖 {owners[path]}。"
                )
            owners[path] = task.id


def validate_plan(plan: DevelopmentPlan, spec: DesignSpecification) -> None:
    validate_spec(spec)
    task_order(plan)
    validate_unique_outputs(plan)
    unique([case for task in plan.tasks for case in task.test_cases], "测试用例")
    requirements = {item.id for item in spec.requirements}
    modules = {item.id: item for item in spec.modules}
    covered = set()
    tested = set()
    for task in plan.tasks:
        if any(len(ids) != len(set(ids)) for ids in (task.module_ids, task.requirement_ids)):
            raise ValueError(f"{task.id} 的模块或需求引用重复")
        unknown_requirements = set(task.requirement_ids) - requirements
        unknown_modules = set(task.module_ids) - modules.keys()
        if unknown_requirements or unknown_modules:
            invalid = "、".join(sorted(unknown_requirements | unknown_modules))
            raise ValueError(
                f"{task.id} 的需求或模块引用不存在：{invalid}。"
                f"照录设计中的需求编号 {'、'.join(sorted(requirements))}，"
                f"模块编号 {'、'.join(sorted(modules))}。"
            )
        expected = ["AC-" + key for key in task.requirement_ids]
        if task.acceptance_ids and sorted(task.acceptance_ids) != sorted(expected):
            raise ValueError(f"{task.id} 验收引用与需求不符")
        for case in task.test_cases:
            if (case.acceptance_id not in expected or task.kind not in {"test", "human"}
                    or weak_acceptance(case.then)):
                raise ValueError(f"{case.id} 测试用例无效或验收引用错误，任务 {task.id} 须为 test/human，"
                                 f"acceptance_id 须从 {expected} 选择，then 须写可观察结果")
        if any(not set(modules[key].requirement_ids).intersection(task.requirement_ids)
               for key in task.module_ids):
            raise ValueError(f"{task.id} 的模块与需求追溯不一致。")
        linked = {ref for key in task.module_ids for ref in modules[key].requirement_ids}
        if set(task.requirement_ids) - linked:
            missing = sorted(set(task.requirement_ids) - linked)
            candidates = [module.id for module in modules.values()
                          if set(module.requirement_ids).intersection(missing)]
            raise ValueError(
                f"{task.id} 的模块与需求追溯不一致。缺少承接 {'、'.join(missing)} 的模块，"
                f"可核对 {'、'.join(candidates)}，或移除任务未实际承接的需求。"
            )
        if task.kind != "test":
            covered.update(task.requirement_ids)
        if task.kind in {"test", "human"}:
            tested.update(task.requirement_ids)
    required = {item.id for item in spec.requirements if item.priority == "Must"}
    if required - covered:
        raise ValueError(f"必需需求缺少开发任务：{sorted(required - covered)}")
    if required - tested:
        raise ValueError(f"必需需求缺少测试或人工验收任务：{sorted(required - tested)}")

def task_order(plan: DevelopmentPlan) -> list[str]:
    ids = unique(plan.tasks, "任务")
    for task in plan.tasks:
        if set(task.depends_on) - ids or task.id in task.depends_on:
            raise ValueError(f"{task.id} 存在无效或自身依赖。")
        if len(set(task.depends_on)) != len(task.depends_on):
            raise ValueError(f"{task.id} 存在重复依赖。")
    try:
        return list(TopologicalSorter({t.id: t.depends_on for t in plan.tasks}).static_order())
    except CycleError as exc:
        path = " → ".join(exc.args[1])
        raise ValueError(f"任务依赖存在循环：{path}。请移除其中一项前置依赖。") from exc


def edited_plan(plan: DevelopmentPlan, edit: PlanEdit) -> DevelopmentPlan:
    if edit.task_id not in {task.id for task in plan.tasks}:
        raise ValueError("找不到要修改的任务，请刷新后重试。")
    changes = {"depends_on": edit.depends_on, "estimate_hours": edit.estimate_hours}
    if edit.done_criteria is not None:
        changes["done_criteria"] = edit.done_criteria
    updated = plan.model_copy(update={"tasks": [
        task.model_copy(update=changes) if task.id == edit.task_id else task
        for task in plan.tasks
    ]})
    task_order(updated)
    return updated


def schedule(plan: DevelopmentPlan, max_parallel: int) -> list[dict]:
    """Compute dependency-only bounds and a timeline that respects the available slots."""
    if not 1 <= max_parallel <= 4:
        raise ValueError("最大并行任务数须为1到4。")
    by_id = {task.id: task for task in plan.tasks}
    order = task_order(plan)
    duration = {key: Decimal(str(task.estimate_hours)) for key, task in by_id.items()}
    zero = Decimal(0)
    finish = {}
    start = {}
    parent = {}
    for key in order:
        dependencies = by_id[key].depends_on
        previous = max(dependencies, key=lambda d: finish[d]) if dependencies else None
        parent[key] = previous
        start[key] = finish[previous] if previous else zero
        finish[key] = start[key] + duration[key]
    critical = set()
    cursor = max(order, key=lambda key: finish[key])
    while cursor:
        critical.add(cursor)
        cursor = parent[cursor]
    remaining, done, running = set(by_id), set(), {}
    planned_start, planned_finish, batches = {}, {}, {}
    rank = {"Must": 0, "Should": 1, "Could": 2}
    now, batch = zero, 0
    while remaining:
        ready = sorted(
            (key for key in remaining if set(by_id[key].depends_on) <= done),
            key=lambda key: (rank[by_id[key].priority], key),
        )[:max_parallel - len(running)]
        if ready:
            batch += 1
        for key in ready:
            batches[key] = batch
            planned_start[key] = now
            planned_finish[key] = running[key] = now + duration[key]
        remaining.difference_update(ready)
        now = min(running.values())
        completed = {key for key, end in running.items() if end == now}
        done.update(completed)
        for key in completed:
            del running[key]
    return [
        {"task_id": key, "batch": batches[key], "earliest_start": float(start[key]),
         "earliest_finish": float(finish[key]), "critical": key in critical,
         "planned_start": float(planned_start[key]), "planned_finish": float(planned_finish[key])}
        for key in order
    ]


def refresh_ready(engineering: Engineering) -> None:
    if not engineering.plan:
        return
    for task in engineering.plan.tasks:
        progress = engineering.tasks.setdefault(task.id, TaskProgress())
        if progress.status in {"pending", "ready"}:
            progress.status = (
                "ready" if all(engineering.tasks.get(d, TaskProgress()).status == "done"
                               for d in task.depends_on) else "pending"
            )


def transition(engineering: Engineering, task_id: str, action: str, evidence: str) -> None:
    if not engineering.plan or engineering.plan_approval != fingerprint(engineering.plan):
        raise ValueError("请先确认当前任务计划。")
    refresh_ready(engineering)
    task = next((t for t in engineering.plan.tasks if t.id == task_id), None)
    if task is None:
        raise ValueError("任务不存在。")
    progress = engineering.tasks[task_id]
    transitions = {
        "start": ({"ready"}, "running"),
        "submit": ({"running"}, "review"),
        "accept": ({"review"}, "done"),
        "reject": ({"review"}, "ready"),
        "block": ({"ready", "running", "review"}, "blocked"),
        "unblock": ({"blocked"}, "pending"),
        "retry": ({"failed"}, "pending"),
    }
    if action not in transitions or progress.status not in transitions[action][0]:
        raise ValueError("当前任务状态不支持这个操作。")
    if not evidence.strip():
        raise ValueError("请填写操作依据、交付证据或阻塞原因。")
    if action in {"start", "unblock", "retry"}:
        if not all(engineering.tasks[d].status == "done" for d in task.depends_on):
            raise ValueError("前置任务尚未通过验收。")
    if action == "start":
        if sum(p.status == "running" for p in engineering.tasks.values()) >= engineering.max_parallel:
            raise ValueError("已达到当前最大并行任务数。")
    if action == "accept" and progress.review_findings:
        raise ValueError("独立审查仍有未解决问题，请退回修复。")
    progress.status = transitions[action][1]
    progress.reason = evidence.strip()
    if action in {"submit", "accept"}:
        progress.evidence = evidence.strip()
    refresh_ready(engineering)


def diagram(engineering: Engineering) -> str:
    if not engineering.plan:
        return "digraph Tasks {}"
    rows = schedule(engineering.plan, engineering.max_parallel)
    critical = {row["task_id"] for row in rows if row["critical"]}
    nodes = []
    palette = {
        "done": ("#ECFDF5", "#10B981"),
        "blocked": ("#FEF2F2", "#EF4444"),
        "failed": ("#FEF2F2", "#EF4444"),
        "review": ("#FFFBEB", "#F59E0B"),
        "ready": ("#EFF6FF", "#3B82F6"),
        "running": ("#EEF2FF", "#6366F1"),
    }
    for task in engineering.plan.tasks:
        state = engineering.tasks.get(task.id, TaskProgress()).status
        label = json.dumps(f"{task.id}  {task.title}\n{STATUS_NAMES[state]}", ensure_ascii=False)
        fill, border = palette.get(state, ("#F8FAFC", "#94A3B8"))
        if task.id in critical:
            border = "#0D9488"
        pen = 2.6 if task.id in critical else 1.3
        nodes.append(
            f'"{task.id}" [label={label}, fillcolor="{fill}", color="{border}", '
            f'fontcolor="#0F172A", penwidth={pen}];'
        )
        nodes.extend(f'"{dep}" -> "{task.id}";' for dep in task.depends_on)
    return (
        'digraph Tasks { rankdir=LR; bgcolor="transparent"; pad="0.2"; nodesep="0.4"; '
        'ranksep="0.55"; '
        'node [shape=box, style="rounded,filled", margin="0.18,0.12", '
        'fontname="PingFang SC, Microsoft YaHei, sans-serif", fontsize=11]; '
        'edge [color="#64748B", penwidth=1.4, arrowsize=0.75]; '
        + " ".join(nodes) + "}"
    )


STATE_COLORS = {
    "pending": "var(--se-text-muted,#64748B)",
    "ready": "var(--se-teal,#0D9488)",
    "running": "var(--se-accent,#2563EB)",
    "review": "var(--se-warning,#D97706)",
    "blocked": "var(--se-danger,#DC2626)",
    "failed": "var(--se-danger,#DC2626)",
    "done": "var(--se-success,#059669)",
}


def _tooltip(task, row, status):
    return html.escape(
        "\n".join(
            [
                f"{task.id} · {task.title} · {STATUS_NAMES[status]}",
                f"负责人　{task.owner}　·　预计 {task.estimate_hours:g} 小时",
                f"排期　{row['planned_start']:g}–{row['planned_finish']:g} 小时",
                "依赖　" + ("、".join(task.depends_on) or "无"),
                "完成标准　" + "；".join(task.done_criteria),
            ]
        )
    )


@protected_export
def timeline_svg(engineering: Engineering) -> str:
    """Render the computed planning data, never treating planned time as actual completion."""
    if not engineering.plan:
        return ""
    rows = schedule(engineering.plan, engineering.max_parallel)
    times = {row["task_id"]: row for row in rows}
    largest = max(row["planned_finish"] for row in rows)
    height = 76 + len(rows) * 38
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 {height}" '
        'width="100%" role="img" aria-label="任务排期甘特图" '
        'style="font-family:var(--se-font-sans,system-ui,sans-serif)">',
        '<g font-size="12" fill="var(--se-text-muted, #64748B)">',
        '<rect x="315" y="6" width="12" height="12" rx="3" fill="var(--se-teal, #0D9488)"/>',
        '<text x="333" y="16">关键路径</text>',
        '<rect x="405" y="6" width="12" height="12" rx="3" fill="var(--se-accent, #2563EB)"/>',
        '<text x="423" y="16">常规任务</text>',
        "</g>",
    ]
    for tick in range(6):
        x = 315 + tick * 112
        parts.extend([
            f'<text x="{x}" y="42" font-size="12" text-anchor="middle" '
            'fill="var(--se-text-muted, #64748B)">'
            f'{largest * tick / 5:.3g} h</text>',
            f'<line x1="{x}" y1="50" x2="{x}" y2="{height - 10}" '
            'stroke="var(--se-border, #E2E8F0)" stroke-dasharray="3 3"/>',
        ])
    tasks = sorted(engineering.plan.tasks, key=lambda t: (times[t.id]["planned_start"], t.id))
    for index, task in enumerate(tasks):
        row = times[task.id]
        x = 315 + row["planned_start"] / largest * 560
        width = max(6.0, task.estimate_hours / largest * 560)
        y = 58 + index * 38
        if index % 2 == 0:
            parts.append(
                f'<rect x="0" y="{y - 4}" width="960" height="34" rx="6" '
                'fill="var(--se-surface-2, #F8FAFC)" opacity="0.65"/>'
            )
        status = engineering.tasks[task.id].status if task.id in engineering.tasks else "pending"
        label = html.escape(f"{task.id[:12]} · {task.title[:9]}")
        colour = "var(--se-teal, #0D9488)" if row["critical"] else "var(--se-accent, #2563EB)"
        detail = _tooltip(task, row, status)
        dur = f"{task.estimate_hours:g}h"
        label_x = x + width + 8
        parts.extend([
            f'<g data-state="{status}" tabindex="0"><title>{detail}</title>',
            f'<text x="10" y="{y + 18}" font-size="13" font-weight="550" '
            f'fill="var(--se-text, #0F172A)">{label}</text>',
            f'<rect x="{x:.1f}" y="{y + 1}" width="{width:.1f}" height="24" rx="6" '
            f'fill="{colour}" opacity="0.30"/>',
            f'<rect x="{x:.1f}" y="{y + 17}" width="{width:.1f}" height="8" rx="3" '
            f'fill="{STATE_COLORS[status]}"/>',
            f'<text x="238" y="{y + 18}" font-size="12" fill="{STATE_COLORS[status]}">'
            f'{STATUS_NAMES[status]}</text>',
            f'<text x="{label_x:.1f}" y="{y + 18}" font-size="11.5" '
            f'fill="var(--se-text-muted, #64748B)">{dur}</text></g>',
        ])
    return "".join(parts) + "</svg>"


@protected_export
def export_plan(engineering: Engineering) -> str:
    if not engineering.plan:
        return ""
    lines = [f"# {engineering.design.title} 开发任务与执行编排",
             f"最大并行任务数 {engineering.max_parallel}",
             "| 任务 | 类型 | 负责人 | 来源需求 | 模块 | 依赖 | 交付物 | 完成标准 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    def clean(value):
        return re.sub(r"[|\r\n]", " ", value)
    for task in engineering.plan.tasks:
        lines.append("| " + " | ".join(map(clean, [
            f"{task.id} {task.title}", task.kind, task.owner, ", ".join(task.requirement_ids),
            ", ".join(task.module_ids), ", ".join(task.depends_on) or "无",
            " / ".join(task.deliverables), " / ".join([*task.acceptance_ids, *task.done_criteria]),
        ])) + " |")
    lines.extend(["", "## 预计执行排期", "| 任务 | 批次 | 开始（小时） | 完成（小时） |",
                  "| --- | --- | --- | --- |"])
    rows = schedule(engineering.plan, engineering.max_parallel)
    for row in sorted(rows, key=lambda r: (r["batch"], r["task_id"])):
        lines.append(f'| {row["task_id"]} | {row["batch"]} | '
                     f'{row["planned_start"]:g} | {row["planned_finish"]:g} |')
    lines.extend(["", "批次为建议计划。完成状态以独立验收和人工签收为准。"])
    return "\n".join(lines)

"""Bounded patches to the H3 skeleton. Only validated artifacts leave this module."""

from pydantic import Field

from assignment1 import funnel, scope_contract
from integration.models import ModelInvalidOutput
from integration.planning import (
    DesignModule,
    DesignSpecification,
    DevelopmentPlan,
    PlanningRecord,
    SpecRequirement,
    missing_flow_modules,
    validate_plan,
)


class DraftRow(SpecRequirement):
    acceptance: str = Field(default="", max_length=1200)


class Draft(DesignSpecification):
    requirements: list[DraftRow] = Field(default_factory=list, max_length=64)
    modules: list[DesignModule] = Field(default_factory=list, max_length=48)


class Patch(PlanningRecord):
    requirements: list[SpecRequirement] = Field(default_factory=list, max_length=32)
    modules: list[DesignModule] = Field(default_factory=list, max_length=24)


def request(model, board, stage, data, schema):
    f = funnel.state(board)
    payload = {"scope_hash": f.baseline.scope_hash, "stage": stage,
               "禁止交付": funnel.context(board)["out_of_scope"],
               "硬约束": funnel.context(board)["hard_constraints"], **data}
    try:
        patch = model.run("scope_repair", "tech", payload, schema)
    except ModelInvalidOutput as error:
        funnel.record_issue(board, stage, "PATCH_FAILED", str(error))
        return None
    f.repairs.append({"stage": stage, "action": "patch", "targets": list(data.get("targets", {}))})
    return patch


def complete_flow_modules(board, spec: DesignSpecification, stage: str, limit: int) -> DesignSpecification:
    """Repair unsigned drafts only. Callers still run full scope and specification validation."""
    if not limit or not (additions := missing_flow_modules(spec)):
        return spec
    revised = spec.model_copy(deep=True)
    for flow in revised.flows:
        flow.module_ids.extend(additions.get(flow.id, []))
    if f := funnel.state(board):
        f.repairs.append({"stage": stage, "action": "complete_flow_modules", "added": additions})
    return revised


def complete(model, board, draft):
    stage = "requirements_spec"
    f = funnel.state(board)
    required = dict(f.baseline.required_features)
    limit = model.config.max_scope_repairs
    draft.scope_hash = f.baseline.scope_hash
    if conflict := funnel.dependency_conflict(board, draft):
        funnel.record_issue(board, stage, "EXCLUDED_DEPENDENCY", conflict[1], path=conflict[0])
        return None
    for row in draft.requirements:
        if required.get(row.id) != row.description or row.priority != "Must":
            funnel.record_issue(board, stage, "UNBOUND_ROW", row.description, feature=row.id,
                                path="requirements", severity="scope", action="normalize")
            # Resolution is committed only if all binding and content checks succeed.
            if not limit:
                return None
    if limit:
        revised, rebound = funnel.normalize_rows(board, draft)
        if revised != draft:
            f.repairs.append({"stage": stage, "action": "normalize", "rebound": rebound})
        draft = revised
        for row in draft.requirements:
            if funnel.restricted(board, row.acceptance):
                # Keep an independently checkable scenario if only a separate add-on was invalid.
                original = row.acceptance
                row.acceptance = funnel.clean_text(board, original)
                if scope_contract.is_placeholder_acceptance(row):
                    row.acceptance = original
                else:
                    f.repairs.append({"stage": stage, "action": "clean_acceptance", "feature": row.id})
    rows = {r.id: r for r in draft.requirements}
    for attempt in range(limit + 1):
        missing = {k: name for k, name in required.items() if k not in rows
                   or scope_contract.is_placeholder_acceptance(rows[k])
                   or funnel.restricted(board, rows[k].acceptance)}
        unmapped = required.keys() - {ref for m in draft.modules for ref in m.requirement_ids}
        if not missing and not unmapped:
            if limit:
                draft.requirements = [DraftRow.model_validate(rows[k].model_dump()) for k in required]
            if len(draft.requirements) > 32 or len(draft.modules) > 24:
                funnel.record_issue(board, stage, "SIZE", "规格超出交付结构上限")
                return None
            spec = DesignSpecification.model_validate(draft.model_dump())
            return complete_flow_modules(board, spec, stage, limit)
        if attempt == limit:
            break
        patch = request(model, board, stage, {
            "targets": missing, "modules_needed": {k: required[k] for k in sorted(unmapped)},
            "existing_module_ids": [m.id for m in draft.modules],
        }, Patch)
        if patch is None:
            break
        progress = False
        for item in patch.requirements:
            if (missing.get(item.id) == item.description and item.priority == "Must"
                    and not scope_contract.is_placeholder_acceptance(item)
                    and not funnel.restricted(board, item.acceptance)):
                rows[item.id] = item
                progress = True
        for m in patch.modules:
            if (set(m.requirement_ids) <= unmapped and m.id not in {v.id for v in draft.modules}
                    and not funnel.restricted(board, m.name + "。" + m.responsibility)):
                draft.modules.append(m)
                progress = True
        if not progress:
            break
    for ref in sorted(missing.keys() | unmapped):
        funnel.record_issue(board, stage, "MISSING_REQUIRED", "验收缺口或缺少合法模块",
                            feature=ref, path="requirements" if ref in missing else "modules")
    f.pending_draft = {**draft.model_dump(), "requirements": [rows[k].model_dump() for k in required if k in rows]}
    return None


class ScopeViolation(ValueError):
    """A known contract failure after bounded normalization."""


def design(model, board, draft):
    """Repair only module links for which the signed outline has no unambiguous mapping."""
    stage = "engineering_design"
    limit = model.config.max_scope_repairs
    baseline = board.engineering.requirements
    if not limit:
        return DesignSpecification.model_validate(funnel.local_repair(board, draft, limit, stage).model_dump())
    if conflict := funnel.dependency_conflict(board, draft):
        raise ScopeViolation(f"{conflict[0]} 存在排除项依赖：{conflict[1]}")
    revised, _ = funnel.normalize_rows(board, draft, baseline)
    missing = {r.id: r.description for r in baseline.requirements
               if not any(r.id in m.requirement_ids for m in revised.modules)}
    if missing:
        patch = request(model, board, stage, {"modules_needed": missing,
                        "existing_module_ids": [m.id for m in revised.modules]}, Patch)
        if not patch:
            raise ScopeViolation(f"缺少模块承接 {sorted(missing)}")
        revised.modules.extend(m for m in patch.modules if set(m.requirement_ids) <= missing.keys())
    spec = funnel.local_repair(board, revised if missing else draft, limit, stage)
    return complete_flow_modules(board, spec, stage, limit)


def report_sections(model, board, sections, *, maximum=4800):
    f = funnel.state(board)
    if not f:
        return
    for name, original in sections.items():
        if not funnel.restricted(board, original):
            continue
        if not model.config.max_scope_repairs:
            raise ScopeViolation(f"{name} 引入非首版能力")
        revised = funnel.clean_text(board, original)
        if len(revised) < 160:
            patch = request(model, board, "technical_report", {
                "chapter": name, "draft": original, "features": dict(f.baseline.required_features),
            }, ChapterPatch)
            if not patch or len(patch.content) > maximum or funnel.restricted(board, patch.content):
                raise ScopeViolation(f"{name} 清理后缺少可靠内容")
            revised = patch.content
        f.repairs.append({"stage": "technical_report", "action": "normalize", "section": name})
        sections[name] = revised


class ChapterPatch(PlanningRecord):
    content: str = Field(min_length=160, max_length=12000)


def task_text(task):
    return "。".join([task.title, task.owner, *task.deliverables, *task.done_criteria,
                     *(v for c in task.test_cases for v in (c.given, c.when, c.then))])


def bind_acceptance(tasks, spec, repairs):
    """Rebuild derived IDs and preserve cases when a unique verification task exists."""
    mapping = {r.id: r.acceptance_id for r in spec.requirements}
    for task in tasks:
        expected = [mapping[ref] for ref in task.requirement_ids]
        if task.acceptance_ids != expected:
            repairs.append(dict(stage="task_decompose", action="bind_acceptance", task=task.id,
                                previous=task.acceptance_ids, expected=expected))
            task.acceptance_ids = expected
    for task in tasks:
        if task.kind in {"test", "human"}:
            continue
        for case in task.test_cases:
            candidates = [t for t in tasks if t.kind in {"test", "human"}
                          and case.acceptance_id in t.acceptance_ids]
            automated = [t for t in candidates if t.kind == "test"]
            if len(automated) == 1:
                candidates = automated
            if len(candidates) != 1:
                raise ValueError(f"{case.id} 缺少唯一的验收任务，请核对 {case.acceptance_id}")
            target = candidates[0]
            target.test_cases.append(case)
            repairs.append(dict(stage="task_decompose", action="move_case", case=case.id,
                                source=task.id, target=target.id))
        task.test_cases = []


def clean_plan(board, plan, config):
    f = funnel.state(board)
    plan.scope_hash = f.baseline.scope_hash
    if not config.max_scope_repairs:
        validate_outputs(board, with_plan=True)
        return plan
    revised = plan.model_copy(deep=True)
    required = dict(f.baseline.required_features)
    modules = {m.id: set(m.requirement_ids) for m in board.engineering.design.modules}
    keep = []
    for task in revised.tasks:
        task.requirement_ids = [ref for ref in task.requirement_ids if ref in required]
        task.module_ids = [m for m in task.module_ids if modules.get(m, set()).intersection(task.requirement_ids)]
        for ref in task.requirement_ids:
            if any(ref in modules[m] for m in task.module_ids):
                continue
            candidates = [m for m, refs in modules.items() if ref in refs]
            if len(candidates) == 1:
                task.module_ids.append(candidates[0])
                f.repairs.append({"stage": "task_decompose", "action": "link_module",
                                  "task": task.id, "requirement": ref, "module": candidates[0]})
        task.title = funnel.clean_text(board, task.title)
        for field in ("done_criteria", "deliverables"):
            setattr(task, field, [v for text in getattr(task, field) if (v := funnel.clean_text(board, text))])
        expected = {"AC-" + ref for ref in task.requirement_ids}
        task.test_cases = [c for c in task.test_cases if c.acceptance_id in expected
                           and not funnel.restricted(board, "。".join([c.given, c.when, c.then]))]
        if task.requirement_ids and task.module_ids and task.title and task.deliverables and task.done_criteria:
            keep.append(task)
    removed = {t.id for t in plan.tasks} - {t.id for t in keep}
    for task in keep:
        task.depends_on = [ref for ref in task.depends_on if ref not in removed]
    bind_acceptance(keep, board.engineering.design, f.repairs)
    revised.tasks = keep
    revised.rationale = funnel.clean_text(board, plan.rationale) or "按首版需求和模块依赖拆解"
    if revised != plan:
        f.repairs.append({"stage": "task_decompose", "action": "normalize", "removed": sorted(removed)})
    revised = DevelopmentPlan.model_validate(revised.model_dump())
    validate_plan(revised, board.engineering.design)
    funnel.validate_text(board, [(t.id, task_text(t)) for t in revised.tasks])
    return revised


def validate_outputs(board, *, with_plan=False):
    f = funnel.state(board)
    report = board.technical_report
    if report:
        if not funnel.bound(f, report):
            raise ScopeViolation("报告范围版本已变化")
        funnel.validate_text(board, report.sections.items())
        funnel.validate_text(board, [(c.id, "。".join([c.given, c.when, c.then])) for c in report.test_cases])
    if with_plan:
        plan = board.engineering.plan
        if not funnel.bound(f, plan):
            raise ScopeViolation("计划范围版本已变化")
        validate_plan(plan, board.engineering.design)
        funnel.validate_text(board, [("计划依据", plan.rationale), *((t.id, task_text(t)) for t in plan.tasks)])

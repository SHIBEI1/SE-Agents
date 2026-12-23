"""Validate task-plan structure, traceability, and dependency ordering."""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path, PurePosixPath
from typing import Any

import yaml


class PlanError(ValueError):
    """Raised when a plan fails a consistency check."""


def load_plan(path: str | Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, yaml.YAMLError) as exc:
        raise PlanError(f"无法读取计划文件：{exc}") from exc
    validate_plan(data)
    return data


def validate_plan(plan: dict[str, Any]) -> None:
    if not isinstance(plan, dict):
        raise PlanError("计划根节点必须是对象")
    tasks = plan.get("tasks")
    declared = plan.get("requirement_ids")
    if not isinstance(tasks, list) or not tasks:
        raise PlanError("tasks 必须是非空列表")
    if not isinstance(declared, list) or not declared:
        raise PlanError("requirement_ids 必须是非空列表")
    if any(not isinstance(req, str) or not req.strip() for req in declared):
        raise PlanError("需求编号必须是非空字符串")
    if len(declared) != len(set(declared)):
        raise PlanError("requirement_ids 中存在重复编号")

    specification = plan.get("specification")
    source = None
    if isinstance(specification, str) and specification.lstrip("\ufeff \r\n\t").startswith("{"):
        from .contracts import parse_design_spec
        source = parse_design_spec(specification)
        if set(declared) != {r["id"] for r in source["requirements"]}:
            raise PlanError("需求集合与基线不一致")
    by_id: dict[str, dict[str, Any]] = {}
    for index, task in enumerate(tasks):
        if not isinstance(task, dict):
            raise PlanError(f"第 {index + 1} 个任务必须是对象")
        task_id = task.get("id")
        if not isinstance(task_id, str) or not task_id.strip():
            raise PlanError(f"第 {index + 1} 个任务缺少有效 id")
        if task_id in by_id:
            raise PlanError(f"任务编号重复：{task_id}")
        by_id[task_id] = task
        for key in ("name", "type"):
            if not isinstance(task.get(key), str) or not task[key].strip():
                raise PlanError(f"{task_id} 缺少有效字段：{key}")
        for key in ("requirements", "depends_on", "outputs", "acceptance"):
            if not isinstance(task.get(key), list):
                raise PlanError(f"{task_id} 的 {key} 必须是列表")
        if task["type"] not in {"code", "test", "doc", "research", "human"}:
            raise PlanError(f"{task_id} 的任务类型不支持：{task['type']}")
        if source:
            refs = task["requirements"]
            if not refs or not all(isinstance(x, str) and x in declared for x in refs):
                raise PlanError(f"{task_id} 缺少有效来源需求")
            modules = [m["id"] for m in source["modules"] if set(refs).intersection(m["requirement_ids"])]
            conditions = {"AC-" + r["id"]: r["acceptance"] for r in source["requirements"] if r["id"] in refs}
            selected = task.setdefault("module_ids", modules)
            if not isinstance(selected, list) or not all(
                isinstance(key, str) and key in modules for key in selected
            ):
                raise PlanError(f"{task_id} 的 module_ids 与设计规格不符")
            for ref in refs:
                owners = {m["id"] for m in source["modules"] if ref in m["requirement_ids"]}
                if owners and owners.isdisjoint(selected):
                    raise PlanError(f"{task_id} 的模块未承接 {ref}")
            for key, expected in (("test_requirements", conditions),
                                  ("acceptance_ids", list(conditions))):
                if task.setdefault(key, expected) != expected:
                    raise PlanError(f"{task_id} 的 {key} 与设计规格不符")
        if not task["acceptance"]:
            raise PlanError(f"{task_id} 必须声明验收条件")
        if not task["outputs"]:
            raise PlanError(f"{task_id} 必须声明预期产物")
        for output in task["outputs"]:
            if not isinstance(output, str) or not output.strip():
                raise PlanError(f"{task_id} 的产物路径必须是非空字符串")
            path = PurePosixPath(output)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in output
                or ":" in output
                or output.startswith("~")
            ):
                raise PlanError(f"{task_id} 的产物路径不安全：{output}")

    used_outputs: dict[str, str] = {}
    for task in tasks:
        task_id = task["id"]
        for output in task["outputs"]:
            if output in used_outputs:
                raise PlanError(
                    f"产物 {output} 同时属于 {used_outputs[output]} 和 {task_id}，每个产物只能有一个负责人"
                )
            used_outputs[output] = task_id

    used: set[str] = set()
    for task in tasks:
        task_id = task["id"]
        for req in task["requirements"]:
            if req not in declared:
                raise PlanError(f"{task_id} 引用了未声明需求：{req}")
            used.add(req)
        for dep in task["depends_on"]:
            if dep not in by_id:
                raise PlanError(f"{task_id} 依赖不存在的任务：{dep}")
            if dep == task_id:
                raise PlanError(f"{task_id} 不能依赖自身")
    uncovered = set(declared) - used
    if uncovered:
        raise PlanError("需求未分配任务：" + ", ".join(sorted(uncovered)))
    _ensure_acyclic(by_id)


def _ensure_acyclic(tasks: dict[str, dict[str, Any]]) -> None:
    indegree = {task_id: 0 for task_id in tasks}
    dependents: dict[str, list[str]] = defaultdict(list)
    for task_id, task in tasks.items():
        for dep in task["depends_on"]:
            indegree[task_id] += 1
            dependents[dep].append(task_id)
    ready = deque(task_id for task_id, degree in indegree.items() if degree == 0)
    visited = 0
    while ready:
        current = ready.popleft()
        visited += 1
        for child in dependents[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    if visited != len(tasks):
        raise PlanError("任务依赖存在循环：" + ", ".join(sorted(k for k, v in indegree.items() if v)))



def compare_plans(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    changed_requirements: set[str] | None = None,
    scope_changed: bool = False,
) -> dict[str, list[str]]:
    """Calculate which tasks need fresh evidence before adopting a candidate."""
    validate_plan(baseline)
    validate_plan(candidate)
    before = {task["id"]: task for task in baseline["tasks"]}
    after = {task["id"]: task for task in candidate["tasks"]}
    added = after.keys() - before.keys()
    removed = before.keys() - after.keys()
    changed = {
        task_id for task_id in before.keys() & after.keys()
        if before[task_id] != after[task_id]
    }
    affected_requirements = (changed_requirements or set()) | (
        set(baseline["requirement_ids"]) ^ set(candidate["requirement_ids"])
    )
    scoped = {
        task_id for task_id, task in after.items()
        if scope_changed or affected_requirements.intersection(task["requirements"])
    }
    direct = added | changed | scoped
    dependents: dict[str, list[str]] = defaultdict(list)
    for task_id, task in after.items():
        for dependency in task["depends_on"]:
            dependents[dependency].append(task_id)
    affected = set(direct)
    queue = deque(sorted(direct))
    while queue:
        for dependent in dependents[queue.popleft()]:
            if dependent not in affected:
                affected.add(dependent)
                queue.append(dependent)
    return {
        "added": sorted(added),
        "removed": sorted(removed),
        "changed": sorted(changed),
        "requirement_impacted": sorted(scoped - added - changed),
        "downstream": sorted(affected - direct),
        "revalidate": sorted(affected),
        "reuse_candidates": sorted(after.keys() - affected),
    }

"""需求—设计—任务—测试验收矩阵。

把已确认的设计规格、任务计划与任务执行进度按需求编号汇总，回答三个问题：

- 每条需求由哪些模块承接、哪些开发任务与验收任务覆盖；
- 每条需求的验收证据是否已经产生（验收任务 ``done`` 才算通过）；
- 哪些需求缺少验收任务、验收未通过或受阻。

本模块只读取黑板数据，不改变流程状态；导出与工作台共用同一份计算，
保证「设计规格如何可靠地进入后续开发」有可核对的证据视图。
"""

from __future__ import annotations

from integration.planning import Engineering

VERIFICATION_KINDS = frozenset({"test", "human"})

STATE_LABELS = {
    "verified": "已验收",
    "in_progress": "验收中",
    "pending": "待验收",
    "failed": "验收未通过",
    "blocked": "验收受阻",
    "uncovered": "缺少验收任务",
}

TASK_STATUS_LABELS = {
    "pending": "待开始",
    "ready": "可开始",
    "running": "进行中",
    "review": "待审查",
    "blocked": "受阻",
    "done": "已验收",
    "failed": "未通过",
}


def _state(development: list[str], verification: list[dict], statuses: dict[str, str]) -> str:
    if not verification:
        return "uncovered"
    verify_status = [item["status"] for item in verification]
    if any(value == "failed" for value in verify_status):
        return "failed"
    if all(value == "done" for value in verify_status):
        return "verified"
    if any(value == "blocked" for value in verify_status) or any(
        statuses.get(ref) == "blocked" for ref in development
    ):
        return "blocked"
    if any(value in {"running", "review", "done"} for value in verify_status) or any(
        statuses.get(ref) in {"running", "review", "done"} for ref in development
    ):
        return "in_progress"
    return "pending"


def requirement_rows(engineering: Engineering) -> list[dict]:
    spec = engineering.design
    plan = engineering.plan
    if spec is None or plan is None:
        return []
    rows = []
    for requirement in spec.requirements:
        modules = [item.id for item in spec.modules if requirement.id in item.requirement_ids]
        development = [
            task for task in plan.tasks
            if task.kind != "test" and requirement.id in task.requirement_ids
        ]
        verification = [
            task for task in plan.tasks
            if task.kind in VERIFICATION_KINDS and requirement.id in task.requirement_ids
        ]
        statuses = {
            task.id: (
                engineering.tasks[task.id].status if task.id in engineering.tasks else "pending"
            )
            for task in plan.tasks
        }
        development_ids = [task.id for task in development]
        verification_rows = [
            {
                "id": task.id,
                "kind": task.kind,
                "status": statuses[task.id],
                "status_label": TASK_STATUS_LABELS.get(statuses[task.id], statuses[task.id]),
            }
            for task in verification
        ]
        state = _state(development_ids, verification_rows, statuses)
        blocked_tasks = [
            task.id for task in [*development, *verification] if statuses[task.id] == "blocked"
        ]
        evidence = [
            engineering.tasks[task.id].evidence.strip()
            for task in verification
            if task.id in engineering.tasks and engineering.tasks[task.id].evidence.strip()
        ]
        rows.append({
            "requirement_id": requirement.id,
            "priority": requirement.priority,
            "description": requirement.description,
            "acceptance": requirement.acceptance,
            "modules": modules,
            "development_tasks": development_ids,
            "verification_tasks": verification_rows,
            "verification_ids": [task.id for task in verification],
            "state": state,
            "state_label": STATE_LABELS[state],
            "blocked_tasks": blocked_tasks,
            "evidence": evidence,
        })
    return rows


def _gaps(rows: list[dict]) -> list[str]:
    gaps = []
    for row in rows:
        ref = row["requirement_id"]
        state = row["state"]
        if state == "uncovered":
            gaps.append(f"{ref}（{row['priority']}）缺少测试或人工验收任务。")
        elif state == "failed":
            failed = "、".join(
                item["id"] for item in row["verification_tasks"] if item["status"] == "failed"
            )
            gaps.append(f"{ref}（{row['priority']}）验收未通过：{failed}。")
        elif state == "blocked":
            gaps.append(
                f"{ref}（{row['priority']}）验收受阻：{'、'.join(row['blocked_tasks']) or '验收任务'}。"
            )
    return gaps


def matrix(engineering: Engineering) -> dict:
    """计算验收矩阵；``complete`` 仅在每条需求都已验收通过时为真。"""
    spec = engineering.design
    plan = engineering.plan
    if spec is None or plan is None:
        reason = "尚未生成设计规格与任务计划。" if spec is None else "尚未生成任务计划。"
        return {
            "planned": False,
            "rows": [],
            "summary": {"total": 0, **{key: 0 for key in STATE_LABELS}},
            "gaps": [reason],
            "complete": False,
        }
    rows = requirement_rows(engineering)
    summary = {"total": len(rows), **{
        key: sum(1 for row in rows if row["state"] == key) for key in STATE_LABELS
    }}
    gaps = _gaps(rows)
    complete = bool(rows) and all(row["state"] == "verified" for row in rows)
    return {
        "planned": True,
        "rows": rows,
        "summary": summary,
        "gaps": gaps,
        "complete": complete,
    }


def _cell(value: str) -> str:
    return " ".join(value.splitlines()).replace("|", r"\|") or "—"


def render_markdown(engineering: Engineering) -> str:
    result = matrix(engineering)
    lines = ["## 需求—设计—任务—测试验收矩阵"]
    if not result["planned"]:
        lines.append(result["gaps"][0])
        return "\n".join(lines)
    lines.extend([
        "| 需求 | 优先级 | 模块 | 开发任务 | 验收任务 | 验收状态 | 验收证据 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ])
    for row in result["rows"]:
        verification = "；".join(
            f"{item['id']}({item['kind']}·{item['status_label']})"
            for item in row["verification_tasks"]
        )
        evidence = "；".join(row["evidence"])
        lines.append("| " + " | ".join(_cell(value) for value in (
            f"{row['requirement_id']} {row['description']}", row["priority"],
            "、".join(row["modules"]) or "无", "、".join(row["development_tasks"]) or "无",
            verification or "无", row["state_label"], evidence or "无",
        )) + " |")
    summary = result["summary"]
    progress = "；".join(
        f"{STATE_LABELS[key]} {summary[key]}" for key in STATE_LABELS if summary[key]
    )
    lines.extend(["", f"验收进度：共 {summary['total']} 条需求；{progress}。"])
    if result["gaps"]:
        lines.append("待处理：" + " ".join(result["gaps"]))
    return "\n".join(lines)

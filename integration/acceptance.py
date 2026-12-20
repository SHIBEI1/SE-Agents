"""需求—设计—任务—测试验收矩阵。

把已确认的设计规格、任务计划与任务执行进度按需求编号汇总，回答三个问题：

- 每条需求由哪些模块承接、哪些开发任务与验收任务覆盖；
- 每条需求的验收证据是否已经产生（验收任务 ``done`` 才算通过）；
- 哪些需求缺少验收任务、验收未通过或受阻。

本模块只读取黑板数据，不改变流程状态；导出与工作台共用同一份计算，
保证「设计规格如何可靠地进入后续开发」有可核对的证据视图。
"""

from __future__ import annotations

from integration.planning import Engineering, fingerprint, weak_acceptance
from integration.secret_guard import protected_export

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
    spec = engineering.design or engineering.requirements
    plan = engineering.plan
    if spec is None:
        return []
    tasks = plan.tasks if plan else []
    rows = []
    for requirement in spec.requirements:
        modules = [item.id for item in spec.modules if requirement.id in item.requirement_ids]
        development = [
            task for task in tasks
            if task.kind != "test" and requirement.id in task.requirement_ids
        ]
        verification = [
            task for task in tasks
            if task.kind in VERIFICATION_KINDS and requirement.id in task.requirement_ids
        ]
        statuses = {
            task.id: (
                engineering.tasks[task.id].status if task.id in engineering.tasks else "pending"
            )
            for task in tasks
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
        flows = [f for f in spec.flows if f.requirement_id == requirement.id]
        cases = [{**case.model_dump(), "task_id": task.id}
                 for task in verification for case in task.test_cases
                 if case.acceptance_id == requirement.acceptance_id]
        gaps = list(requirement.verification_gaps)
        if weak_acceptance(requirement.acceptance, requirement.description) or requirement.acceptance.startswith("验证缺口"):
            gaps.append("缺少可验证的验收条件")
        rows.append({
            "acceptance_id": requirement.acceptance_id,
            "test_cases": cases,
            "verification_gaps": gaps,
            "flows": [f.id for f in flows],
            "interfaces": sorted({key for f in flows for key in f.interface_ids}),
            "entities": sorted({key for f in flows for key in f.entity_ids}),
            "source_ids": [],
            "user_confirmed": None,
            "requirement_id": requirement.id,
            "priority": requirement.priority,
            "description": requirement.description,
            "acceptance": requirement.acceptance,
            "modules": modules,
            "development_tasks": development_ids,
            "verification_tasks": verification_rows,
            "verification_ids": [task.id for task in verification],
            "state": state if plan else "unplanned",
            "state_label": STATE_LABELS[state] if plan else "待拆解",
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
    gaps.extend(f"{row['requirement_id']} {gap}" for row in rows for gap in row["verification_gaps"])
    complete = bool(rows) and not gaps and all(row["state"] == "verified" for row in rows)
    return {
        "planned": True,
        "rows": rows,
        "summary": summary,
        "gaps": gaps,
        "complete": complete,
    }


def trace_matrix(board):
    """Board-aware export, including drafts. Never infer a case from a task status."""
    from assignment1 import funnel, traceability

    eng = board.engineering or Engineering()
    result = matrix(eng)
    spec = eng.design or eng.requirements
    if not spec:
        return result
    if not result["planned"]:
        result["rows"] = requirement_rows(eng)
        result["summary"]["total"] = len(result["rows"])
        result["summary"]["unplanned"] = len(result["rows"])
    result["stage"] = "plan" if result["planned"] else "design" if eng.design else "requirements"
    result["spec_hash"] = fingerprint(spec)
    result["title"] = spec.title
    result["overview"] = spec.overview
    result["plan_hash"] = fingerprint(eng.plan) if eng.plan else None
    result["signoffs"] = {role: item.model_dump() for role, item in board.signoffs.items()}
    result["sources"] = traceability.user_sources(board) if board.deliberation else {"USER-IDEA": board.idea}
    result["tasks"] = [t.model_dump() for t in eng.plan.tasks] if eng.plan else []
    result["design"] = {k: getattr(spec, k) for k in ("constraints", "assumptions")}
    for key in ("modules", "interfaces", "entities", "flows"):
        result["design"][key] = [item.model_dump() for item in getattr(spec, key)]
    baseline = eng.requirements or spec
    result["baseline_hash"] = fingerprint(baseline)
    approved = eng.requirements_approval if eng.requirements else eng.design_approval
    confirmations = [d for d in board.decisions if d.kind == (
        "requirements_confirm" if eng.requirements else "design_confirm"
    ) and d.value.get("snapshot") == fingerprint(baseline) and d.value.get("approve")]
    confirmed = bool(approved == fingerprint(baseline) and confirmations and confirmations[-1].actor == "human")
    trace = board.deliberation.trace if board.deliberation else None
    links = {}
    try:
        if eng.design_approval:
            traceability.verify_delivery(board, with_plan=bool(eng.plan))
        elif eng.plan:
            result["complete"] = False
            result["gaps"].append("设计尚未确认")
        if eng.plan and not eng.plan_approval:
            result["complete"] = False
        if approved and approved != fingerprint(baseline):
            raise ValueError("确认版本已变化")
        if eng.plan_approval and eng.plan_approval != result["plan_hash"]:
            raise ValueError("计划版本已变化")
        if spec.requirements != baseline.requirements:
            raise ValueError("需求与设计版本不一致")
        if trace:
            if not eng.design_approval:
                traceability.verify_baseline_trace(board)
            links = {item.requirement_id: item for item in trace.links}
        funnel.guard(board)
    except ValueError as exc:
        result["gaps"].append(str(exc))
        links.clear()
        result["complete"] = confirmed = False
    decisions = traceability.approved_decisions(board)
    result["decisions"] = {d.id: d.model_dump() for d in decisions}
    result["claims"] = {c.id: c.rationale for c in board.claims}
    result["issues"] = {i.id: i.reason for i in [
        *(board.deliberation.objection_history if board.deliberation else []), *board.objections
    ]}
    result["evidence"] = {e.id: e.model_dump() for e in board.evidence}
    result["decision_log"] = {d.id: d.model_dump() for d in board.decisions}
    result["decision_context"] = spec.decision_context.model_dump() if spec.decision_context else None
    result["proposal"] = board.proposal.model_dump() if board.proposal else None
    frozen = funnel.state(board)
    result["proposal_id"] = (
        f"{board.proposal.option_id}@{board.proposal.option_version or '?'}/r{board.proposal.revision}"
        if board.proposal else None
    )
    result["features"] = funnel.registry(frozen) if frozen else {}
    result["scope_changes"] = frozen.reopen_history if frozen else []
    result["scope_decisions"] = [d.model_dump() for d in board.decisions
                                 if frozen and d.id in frozen.decision_refs]
    for row in result["rows"]:
        ref = row["requirement_id"]
        link = links.get(ref)
        if link:
            row["source_ids"] = link.source_ids
            row["source_reason"] = link.rationale
        row["decision_ids"] = [key for key in row["source_ids"] if key in result["decisions"]]
        row["proposal_id"] = result["proposal_id"] if link else None
        row["feature_id"] = ref if ref in result["features"] else None
        row["scope_confirmed"] = bool(frozen and ref in result["features"] and any(
            d["kind"] in {"funnel_tradeoff", "funnel_reopen"} and d["actor"] == "human"
            for d in result["scope_decisions"]
        ))
        row["user_confirmed"] = confirmed
        if board.technical_report:
            seen = {(c["given"], c["when"], c["then"]) for c in row["test_cases"]}
            row["test_cases"].extend(
                {**case.model_dump(), "task_id": None} for case in board.technical_report.test_cases
                if case.acceptance_id == row["acceptance_id"] and (case.given, case.when, case.then) not in seen
            )
        if row["state"] == "verified" and any(
            not eng.tasks[t].evidence.strip() for t in row["verification_ids"]
        ):
            row["verification_gaps"].append("验收任务已结束，缺少验收证据")
        if not row["test_cases"]:
            row["verification_gaps"].append("尚未登记测试用例")
        if not row["source_ids"]:
            row["verification_gaps"].append("尚未建立需求来源映射")
        if row["verification_gaps"]:
            result["complete"] = False
            for gap in row["verification_gaps"]:
                if f"{ref} {gap}" not in result["gaps"]:
                    result["gaps"].append(f"{ref} {gap}")
    return result


def _cell(value: str) -> str:
    return " ".join(value.splitlines()).replace("|", r"\|") or "—"


@protected_export
def render_markdown(engineering: Engineering, *, board=None) -> str:
    result = trace_matrix(board) if board else matrix(engineering)
    lines = ["## 需求—设计—任务—测试验收矩阵"]
    if board and result.get("title"):
        lines.extend(["", f"**{_cell(result['title'])}**　方案 {_cell(result['proposal_id'] or '未登记')}",
                      f"规格指纹 `{result['spec_hash']}`", ""])
    if not result["planned"]:
        lines.append(result["gaps"][0])
        if not result["rows"]:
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
    lines.extend(["", "| 需求 | 来源 | 用户确认规格 | 流程 / 接口 / 实体 | 验收条件 | 测试用例 | 验证缺口 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"])
    for row in result["rows"]:
        cases = "；".join(
            f"{c['id']} ({c['task_id'] or '技术报告'}) Given {c['given']} When {c['when']} Then {c['then']}"
            for c in row["test_cases"]
        )
        lines.append("| " + " | ".join(_cell(value) for value in (
            row["requirement_id"], "、".join(row["source_ids"]) or "未登记",
            {None: "未知", True: "是", False: "仅人工确认范围" if row.get("scope_confirmed")
             else "无人工确认记录"}[row["user_confirmed"]],
            " / ".join("、".join(row[key]) or "—" for key in ("flows", "interfaces", "entities")),
            f"{row['acceptance_id']} {row['acceptance']}", cases or "尚未登记",
            "；".join(row["verification_gaps"]),
        )) + " |")
    if board:
        lines.extend(["", *[f"- {_cell(key)}　{_cell(text)}" for key, text in result["sources"].items()],
                      *[f"- {key}　{_cell(d['title'])}　{_cell(d['rationale'])}"
                        for key, d in result["decisions"].items()]])
    summary = result["summary"]
    progress = "；".join(
        f"{STATE_LABELS[key]} {summary[key]}" for key in STATE_LABELS if summary[key]
    )
    progress = progress or "待拆解"
    lines.extend(["", f"验收进度：共 {summary['total']} 条需求；{progress}。"])
    if result["gaps"]:
        lines.append("待处理：" + " ".join(result["gaps"]))
    return "\n".join(lines)

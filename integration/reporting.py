from __future__ import annotations

from assignment1 import deliberation as rules

from integration import acceptance
from integration.planning import DesignSpecification, export_plan
from integration.presentation import (
    EVIDENCE,
    ISSUE_KIND,
    ISSUE_STATUS,
    SIGNOFF,
    STAGES,
    STATUS,
    decision_text,
    zh,
)
from integration.schemas import ROLE_NAMES, Blackboard, Deliberation, RunConfig, canonical, digest
from integration.secret_guard import protected_export


def technical_body(title: str, body: str) -> str:
    first, _, rest = body.strip().partition("\n")
    if first.startswith("#") and first.lstrip("#").strip() == title:
        body = rest.lstrip()
    if title == "默认设计决策与待验证假设":
        body = body.replace("。。", "。")
    return body


@protected_export
def export_json(board: Blackboard, config: RunConfig, run: dict, calls: list[dict]) -> str:
    snapshot = digest(board.proposal.model_dump()) if board.proposal else None
    review = next(
        (item for item in reversed(board.decisions) if item.kind == "proposal_confirm"
         and item.value.get("snapshot") == snapshot), None,
    )
    return canonical(
        {
            "run_id": run["id"],
            "name": run["name"],
            "revision": run["revision"],
            "status": run["status"],
            "config": config.model_dump(),
            "blackboard": board.model_dump(),
            "trace_matrix": acceptance.trace_matrix(board),
            "rankings": rules.rankings(board, config.weights),
            "calls": calls,
            "user_review": "not_reviewed" if not review else (
                "approved" if review.value["approve"] else "returned"
            ),
        }
    )


def _cell(value: str) -> str:
    return " ".join(value.splitlines()).replace("|", r"\|")


def _table(headers, rows):
    return "\n".join([
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows),
    ])


def _append_decisions(sections, spec, deliberation):
    if context := spec.decision_context:
        status = "待验证，通过后方可实施" if context.execution_status == "conditional" else "可进入后续设计"
        sections.extend([
            "## 决策与实施状态",
            f"{context.option_id}@v{context.option_version} · {status}",
            "相关决策 " + "、".join(context.decision_ids),
        ])
        for title, values in (
            ("用户明确要求", context.user_requirements), ("自主推断的需求", context.inferred_requirements),
            ("硬约束", context.hard_constraints), ("接受的风险与保留意见", context.accepted_risks),
            ("实施前待验证条件", context.verification_conditions),
        ):
            if values:
                sections.extend([f"### {title}", _table(["编号", "内容"], list(values.items()))])
    if deliberation and (f := deliberation.funnel_state) and f.scope_frozen:
        if f.baseline:
            sections.append(f"H3 范围版本 {f.baseline.version} · `{f.baseline.scope_hash}` · {f.spec_status}")
            if f.spec_status == "BLOCKED":
                sections.append("阻断草稿，不能用于交付。")
        sections.extend(["## 首版范围与人工决策", _table(["范围", "内容"], [
            ("必需", "、".join(f.required_features)), ("排除", "、".join(f.excluded_features) or "无"),
            ("延期", "、".join(f.deferred_features) or "无"), ("决策引用", "、".join(f.decision_refs)),
        ])])
    if deliberation and deliberation.trace:
        sections.extend(["## 需求来源", _table(["需求编号", "来源", "依据"], [
            (item.requirement_id, "、".join(item.source_ids), item.rationale)
            for item in deliberation.trace.links
        ])])
        if deliberation.trace.unresolved_conditions:
            sections.extend(["## 待验证条件与剩余风险", _table(["编号", "内容"], [
                (ref, text) for ref, text in deliberation.trace.unresolved_conditions.items()
            ])])
        for decision in deliberation.design_decisions:
            if decision.status != "approved":
                continue
            sections.extend([
                f"### {decision.id} · {decision.title} · v{decision.option_version}",
                decision.rationale,
                " · ".join([*decision.source_claim_ids, *decision.source_decision_ids,
                            *decision.objection_ids, *decision.evidence_ids]),
            ])


def _append_pages_and_visual_system(sections: list[str], spec: DesignSpecification) -> None:
    if spec.pages:
        mode_labels = {"spa_fetch": "静态页 + JS Fetch", "ssr_simple": "服务端简单占位渲染", "static": "纯静态页面"}
        has_layout = any(p.layout_region or p.dom_contract for p in spec.pages)
        headers = ["编号", "页面", "路由", "渲染方式", "所属模块", "调用接口", "核心控件", "界面状态"]
        if has_layout:
            headers.extend(["布局区域", "DOM 契约"])
        rows = []
        for p in spec.pages:
            row = [
                p.id, p.name, p.route, mode_labels.get(p.render_mode, p.render_mode),
                p.module_id, "、".join(p.api_endpoints) or "无",
                "、".join(p.components) or "—", "、".join(p.states) or "—",
            ]
            if has_layout:
                row.extend([p.layout_region or "—", "、".join(p.dom_contract) or "—"])
            rows.append(tuple(row))
        sections.extend(["## 前端页面与交互契约", _table(headers, rows)])
    if spec.visual_system is not None:
        vs = spec.visual_system
        vs_lines = [f"- **风格定位**：{vs.style_name or 'VisLexicon'}"]
        if vs.north_star:
            vs_lines.append(f"- **审美北极星**：{vs.north_star}")
        if vs.color_tokens:
            vs_lines.append("- **语义色彩令牌**：" + "；".join(f"`{k}`={v}" for k, v in vs.color_tokens.items()))
        if vs.anti_patterns:
            vs_lines.append("- **反模式禁令**：" + "；".join(vs.anti_patterns[:6]))
        if vs.verification_checklist:
            vs_lines.append("- **自检清单**：" + "；".join(vs.verification_checklist[:6]))
        sections.extend(["## 视觉与交互设计规范（VisLexicon）", "\n".join(vs_lines)])


@protected_export
def export_design_spec(
    spec: DesignSpecification, *, confirmed: bool, deliberation: Deliberation | None = None,
) -> str:
    sections = [
        f"# {spec.title} · 设计规格",
        "已确认" if confirmed else "待确认",
        spec.overview,
        "## 需求与验收标准",
        _table(["编号", "优先级", "需求", "验收标准"], [
            (r.id, r.priority, r.description, r.acceptance) for r in spec.requirements
        ]),
        "## 模块与需求追溯",
        _table(["编号", "名称", "职责", "来源需求"], [
            (m.id, m.name, m.responsibility, "、".join(m.requirement_ids)) for m in spec.modules
        ]),
    ]
    gaps = [(r.id, gap) for r in spec.requirements for gap in r.verification_gaps]
    if gaps:
        sections.extend(["## 待确认的验收缺口", _table(["需求", "问题"], gaps)])
    if spec.interfaces:
        sections.extend(["## 接口契约", _table(["编号", "名称", "调用方", "被调用方", "约定"], [
            (i.id, i.name, i.source_module, i.target_module or "外部", i.contract)
            for i in spec.interfaces
        ])])
    if spec.entities:
        sections.extend(["## 数据实体", _table(["编号", "名称", "模块", "字段"], [
            (e.id, e.name, e.module_id, "、".join(e.fields)) for e in spec.entities
        ])])
    if spec.flows:
        sections.extend(["## 业务流程", _table(["编号", "需求", "模块", "接口", "实体", "步骤"], [
            (f.id, f.requirement_id, "、".join(f.module_ids), "、".join(f.interface_ids),
             "、".join(f.entity_ids), " → ".join(f.steps)) for f in spec.flows
        ])])
    _append_pages_and_visual_system(sections, spec)
    for title, items in (("约束", spec.constraints), ("待验证假设", spec.assumptions)):
        if items:
            sections.extend([f"## {title}", "\n".join(f"- {item}" for item in items)])
    _append_decisions(sections, spec, deliberation)
    return "\n\n".join(sections) + "\n"


@protected_export
def export_technical_report(board: Blackboard, name: str) -> str:
    report = board.technical_report
    if report is None:
        raise ValueError("当前任务没有技术报告。")
    needs_review = board.outcome == "partial" or (
        board.engineering and board.engineering.design_review_pending
    )
    status = "待复核草案" if needs_review else "设计报告"
    lines = [
        f"# {name} · 软件开发技术报告",
        f"{status} · 生成模型 `{report.model}`",
        "## 用户原始想法",
        board.idea,
    ]
    replies = [row.value["reply"] for row in board.decisions if row.kind == "design_clarify"]
    if replies:
        lines.extend(["## 用户对关键问题的答复", *replies])
    lines.extend(
        f"## {title}\n\n{technical_body(title, body)}"
        for title, body in report.sections.items()
    )
    return "\n\n".join(lines) + "\n"


@protected_export
def export_markdown(board: Blackboard, config: RunConfig, run: dict, calls: list[dict]) -> str:
    if board.engineering and board.engineering.plan and not board.project_build:
        return export_plan(board.engineering) + "\n\n" + acceptance.render_markdown(
            board.engineering, board=board
        ) + "\n"
    appendix = ("\n\n" + acceptance.render_markdown(board.engineering, board=board)
                if board.engineering and (board.engineering.requirements or board.engineering.design) else "")
    if board.technical_report:
        return export_technical_report(board, run["name"]) + appendix
    if board.engineering and board.engineering.design:
        spec = board.engineering.design
        return export_design_spec(
            spec, confirmed=bool(board.engineering.design_approval), deliberation=board.deliberation,
        ) + appendix
    mode = "模拟演示" if config.mode == "mock" else config.model
    status = "可供用户审阅" if run["status"] == "completed" else "部分结果"
    lines = [
        f"# {run['name']} · {'论证报告' if board.proposal else '论证摘要'}",
        f"{mode} · 第 {run['revision']} 版记录 · {status}",
        f"任务状态为{STATUS[run['status']]}，等待用户审阅。",
    ]
    if board.stop_reason:
        lines.append(zh(board.stop_reason))
    if run.get("error"):
        lines.append(zh(run["error"]))
    if config.mode == "mock":
        lines.append("模拟模式使用固定场景响应，用于演示协作流程。")
    if board.proposal:
        lines.extend(
            [
                f"选定{zh(board.proposal.option_id)} · 论证方案第 {board.proposal.revision + 1} 版",
                *(
                    f"## {zh(title)}\n\n{zh(section)}"
                    for title, section in board.proposal.sections.items()
                ),
            ]
        )
    else:
        lines.extend(["## 软件想法", board.idea])

    _append_candidates(lines, board, config)
    _append_discussion(lines, board)
    lines.append("## 用量")
    known = sum(row["tokens"] or 0 for row in calls)
    unknown = sum(row["tokens"] is None for row in calls)
    lines.append(f"请求 {len(calls)} 次，已知词元 {known} 个，用量未知请求 {unknown} 次。")
    if appendix:
        lines.append(appendix)
    return "\n\n".join(lines) + "\n"


def _append_candidates(lines, board, config):
    lines.append("## 候选比较")
    ranks = {item["option_id"]: item for item in rules.rankings(board, config.weights)}
    for option in board.options:
        row = ranks.get(option.id)
        score = (
            "未进入评分"
            if row is None
            else ("评分不足" if row["score"] is None else f"总分 {row['score']:.3f}")
        )
        support = "" if row is None else f"，有效支持 {row['consensus']:.0%}"
        lines.append(
            f"- **{zh(option.id)} {zh(option.title)}** · {score}{support} · {zh(option.approach)}"
        )
        for item in option.assumptions:
            lines.append(
                f"  - {zh(item.id)}（{EVIDENCE[item.status]}）"
                f"{zh(item.statement)}。{zh(item.verification_plan)}"
            )


def _append_discussion(lines, board):
    lines.append("## 保留分歧与证据")
    for issue in board.objections:
        severity = "重大" if issue.severity == "major" else "一般"
        lines.append(
            f"- {zh(issue.id)} → {zh(issue.option_id)} · {ISSUE_KIND[issue.kind]} · {severity}"
            f" · {ISSUE_STATUS[issue.status]}。{zh(issue.reason)}。后续处理：{zh(issue.action)}"
        )
    for item in board.evidence:
        lines.append(
            f"- {zh(item.id)}（{EVIDENCE[item.judgment]}）用户材料 {item.source} · {zh(item.excerpt)}"
        )

    lines.append("## 观点与决定")
    for claim in board.claims:
        lines.append(
            f"- {zh(claim.id)} → {zh(claim.option_id)} · {ROLE_NAMES[claim.author]} · {zh(claim.rationale)}"
        )
    for decision in board.decisions:
        actor = {"demo": "演示", "human": "用户", "agent": "Agent",
                 "orchestrator": "编排器"}[decision.actor]
        lines.append(
            f"- {zh(decision.id)} · {STAGES[decision.kind]} · {actor} · {decision_text(decision)}"
        )
        if decision.reason != decision_text(decision):
            lines.append(f"  - {zh(decision.reason)}")

    lines.append("## 专家签署")
    for role, label in ROLE_NAMES.items():
        item = board.signoffs.get(role)
        if item:
            conditions = (
                f" · 条件 {'、'.join(map(zh, item.condition_ids))}" if item.condition_ids else ""
            )
            lines.append(f"- {label} · {SIGNOFF[item.verdict]} · {zh(item.reason)}{conditions}")
        else:
            lines.append(f"- {label} · 尚未签署")

from __future__ import annotations

import streamlit as st
from assignment3.observability.charts import debate_chart, render_chart, score_chart

from assignment1.deliberation import rankings
from integration.budgets import PHASE_LABELS, PHASE_TASKS
from integration.presentation import (
    EVIDENCE,
    ISSUE_KIND,
    ISSUE_STATUS,
    STAGES,
    STANCE,
    ranking_rows,
)
from integration.schemas import DIMENSIONS, ROLE_NAMES, Blackboard, RunConfig, StageBudget
from integration.ui_theme import (
    render_metric_strip,
    render_section_header,
    render_status_pills,
)

ORIGINS = {"user": "用户原话", "inference": "推断", "hypothesis": "待验证假设"}
OPTION_STATUS = {
    "active": "参与比较", "merged": "已合并", "superseded": "历史版本",
    "rejected": "已淘汰", "conditional": "有条件可行", "selected": "已选",
}
STRATEGY = {
    "conservative": "低成本首版", "innovative": "探索新机制", "user_centric": "按用户场景设计",
    "reverse": "反向检视", "combinational": "融合互补机制", "evidence_driven": "优先可验证",
}
RELATIONS = {
    "supports": "支持", "attacks": "质疑", "responds_to": "回应", "revises": "修订",
    "combines": "融合", "resolves": "复核处置", "derives_from": "来源",
}
SEMANTICS = {"DUPLICATE": "重复", "COMPLEMENTARY": "互补", "DISTINCT": "不同", "CONFLICTING": "冲突"}
DECISION_STATUS = {"proposed": "待确认", "approved": "已确认", "superseded": "历史裁决"}
ACTORS = {**ROLE_NAMES, "program": "程序", "human": "用户", "demo": "演示回答"}


def text_list(items) -> str:
    return "、".join(items) if items else "—"


def table(rows: list[dict], empty: str) -> None:
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.caption(empty)


def problem_view(board: Blackboard) -> None:
    ledger = board.deliberation
    problem = ledger.problem
    st.markdown("#### 问题定义与约束")
    if problem:
        st.write(problem.problem_statement.text)
        st.caption(f"{problem.problem_id} · v{problem.version} · {text_list(problem.source_ids)}")
        groups = {
            "目标用户": problem.stakeholders, "场景": problem.scenarios, "痛点": problem.pain_points,
            "目标": problem.goals, "非目标": problem.non_goals, "硬约束": problem.hard_constraints,
            "软约束": problem.soft_constraints, "偏好": problem.preferences,
            "待验证假设": problem.assumptions, "成功标准": problem.success_criteria,
        }
        table([
            {"编号": item.id, "类别": category, "内容": item.text, "来源类型": ORIGINS[item.origin],
             "来源": text_list(item.source_ids)}
            for category, entries in groups.items() for item in entries
        ], "问题定义尚未添加具体条目。")
    elif board.frame:
        st.write(board.frame.goal)
        st.caption(board.frame.constraints)
    else:
        st.caption("问题定义尚未生成。")
    if ledger.problem_history:
        with st.expander("问题定义的历史版本"):
            for item in ledger.problem_history:
                st.write(f"{item.problem_id}@v{item.version} · {item.problem_statement.text}")
    st.markdown("#### 探索维度矩阵")
    quality = ledger.divergence_quality
    covered = quality.coverage_by_dimension if quality else {}
    table([
        {"维度": f"{dim.id} · {dim.label}", "选择": f"{item.id} · {item.label}",
         "机制": item.mechanism, "有效方案采用": item.id in covered.get(dim.id, []) if quality else None}
        for dim in ledger.exploration_dimensions for item in dim.choices
    ], "探索维度尚未登记。")
    if quality:
        st.caption(f"{quality.distinct_count} 个实质不同的候选 · 本轮新增 {quality.new_contributions} 个")
        st.write(quality.reason)
    if ledger.strategy_allocations:
        with st.expander("本轮探索策略"):
            table([
                {"阶段": STAGES[item.phase], "角色": ACTORS[item.role], "策略": STRATEGY[item.strategy],
                 "重点选项": text_list(item.focus.values()), "原因": item.reason}
                for item in ledger.strategy_allocations
                if problem and (item.problem_id, item.problem_version) == (problem.problem_id, problem.version)
            ], "这个问题版本尚未分配策略。")


def candidate_view(board: Blackboard, key: str) -> None:
    ledger = board.deliberation
    st.markdown("#### 候选方案")
    claims = {item.id: item for item in board.claims}
    for option in board.options:
        status_tone = {
            "selected": "success",
            "active": "accent",
            "conditional": "warning",
            "merged": "teal",
            "rejected": "danger",
            "superseded": "default",
        }.get(option.status, "default")
        with st.container(border=True):
            st.markdown(f"**{option.id}@v{option.version} · {option.title}**")
            roles = dict.fromkeys(ACTORS[claims[ref].author] for ref in option.claim_ids if ref in claims)
            render_status_pills([
                ("状态", OPTION_STATUS[option.status], status_tone),
                ("贡献角色", text_list(roles), "default"),
            ])
            st.write(option.approach)
            st.write(f"优点　{text_list(option.benefits or [option.value])}")
            st.write(f"限制与风险　{text_list([option.limitations, *option.inherited_limitations])}")
            if option.change_reason or option.elimination_reason:
                st.write(option.change_reason or option.elimination_reason)
            if option.merged_into:
                st.caption(f"并入 {option.merged_into}")
            if option.hard_constraint_results:
                table([
                    {"约束": check.constraint_id, "结果": check.result, "依据": check.rationale,
                     "材料": text_list(check.evidence_ids)}
                    for check in option.hard_constraint_results
                ], "尚未筛查约束。")
            differences = [
                {"对照候选": row.right_id if row.left_id == option.id else row.left_id,
                 "关系": SEMANTICS[row.relationship], "依据": row.rationale}
                for row in ledger.semantic_relations
                if (row.left_id, row.left_version) == (option.id, option.version)
                or (row.right_id, row.right_version) == (option.id, option.version)
            ]
            table(differences, "这个版本暂无成对比较记录。")
    if board.options or ledger.option_history:
        st.markdown("#### 融合与版本演化")
        versions = [*ledger.option_history, *board.options]
        ref = st.selectbox(
            "查看候选的演化", list(dict.fromkeys(item.id for item in versions)), key=f"{key}-versions",
        )
        table([
            {"版本": f"{item.id}@v{item.version}",
             "父版本": text_list([f"{parent}@v{version}" for parent, version in item.parent_versions.items()]),
             "状态": OPTION_STATUS[item.status], "原因": item.elimination_reason or item.change_reason or "—",
             "核心机制": item.approach}
            for item in versions if item.id == ref
        ], "这个候选暂无版本。")
    else:
        st.caption("候选方案尚未生成。")


def arguments_view(board: Blackboard, key: str) -> None:
    ledger = board.deliberation
    st.markdown("#### 观点关系")
    options = list(dict.fromkeys([*(event.option_id for event in ledger.events),
                                  *(o.id for o in board.options if o.version > 1 or o.parent_option_ids)]))
    if options:
        chosen = st.selectbox("按候选筛选发言", ["全部", *options], key=f"{key}-arguments")
        render_chart(debate_chart(board, chosen))
        table([
            {"事件": item.id, "角色": ACTORS[item.author], "关系": RELATIONS[item.relation],
             "候选": f"{item.option_id}@v{item.option_version}", "指向": text_list(item.target_ids),
             "内容": item.content, "依据": item.rationale}
            for item in ledger.events if chosen in {"全部", item.option_id}
        ], "没有与此候选关联的发言。")
    else:
        st.caption("结构化发言尚未记录。")
    st.markdown("#### 重大异议与处理进度")
    for issue in [item for item in board.objections if item.severity == "major"]:
        with st.expander(f"{issue.id} · {issue.option_id}@v{issue.option_version} · {ISSUE_STATUS[issue.status]}"):
            st.caption(f"{ACTORS[issue.author]} · {ISSUE_KIND[issue.kind]}")
            if issue.blocking_level:
                st.caption(f"{issue.blocking_level} · 归属 {issue.decision_owner} · 可复查当前版本")
            st.write(issue.reason)
            st.write(issue.action)
            table([
                {"变化": f"{ISSUE_STATUS[item.from_status]} → {ISSUE_STATUS[item.to_status]}",
                 "人物": ACTORS[item.actor], "版本": item.option_version, "原因": item.rationale,
                 "证据": text_list(item.evidence_ids)}
                for item in issue.transitions
            ], "该异议尚未发生状态转换。")
    if not any(item.severity == "major" for item in board.objections):
        st.caption("当前没有已登记的重大异议。")
    if board.evidence:
        with st.expander("登记过的事实材料"):
            table([
                {"编号": item.id, "来源": item.source, "核查结论": EVIDENCE[item.judgment], "摘要": item.excerpt}
                for item in board.evidence
            ], "暂无材料。")


def trade_view(board: Blackboard, config: RunConfig, key: str) -> None:
    ledger = board.deliberation
    st.markdown("#### 评分与分歧")
    render_chart(score_chart(board))
    table(ranking_rows(rankings(board, config.weights)), "尚未给出加权评分。")
    if ledger.score_summaries:
        option_id = st.selectbox("查看评分维度", list(ledger.score_summaries), key=f"{key}-scores")
        row = ledger.score_summaries[option_id]
        table([
            {"维度": DIMENSIONS[name], "均值": value.mean, "最低": value.minimum, "最高": value.maximum,
             "缺少评分": text_list(ACTORS[role] for role in value.missing_roles) if value.missing_roles else "—",
             "分歧角色": text_list([ACTORS[role] for role in row.disagreements.get(name, [])])}
            for name, value in row.dimensions.items()
        ], "暂无评分数据。")
        for role, reason in row.opposition.items():
            st.write(f"{ACTORS[role]} · {STANCE['oppose']} · {reason}")
        for role, ids in row.conditions.items():
            st.caption(f"{ACTORS[role]} · 条件 {text_list(ids)}")
        for item in ledger.score_changes:
            if item.option_id == option_id:
                st.caption(f"v{item.option_version} · {ACTORS[item.role]} · {item.reason}")
    table([
        {"被支配候选": option_id, "更优候选": text_list(refs)}
        for option_id, refs in ledger.dominated_by.items()
    ], "当前没有已登记的帕累托淘汰项。")
    st.markdown("#### 设计决策")
    for decision in ledger.design_decisions:
        with st.expander(f"{decision.id} · {decision.title} · {DECISION_STATUS[decision.status]}"):
            st.write(decision.rationale)
            st.caption(f"{decision.selected_option}@v{decision.option_version} · {decision.approved_by or '待确认'}")
            table([
                {"未选候选": ref, "依据": reason} for ref, reason in decision.rejected_options.items()
            ], "当前记录没有其他备选。")
            table([
                {"关联观点": text_list(decision.source_claim_ids), "关联异议": text_list(decision.objection_ids),
                 "人工裁决": text_list(decision.source_decision_ids),
                 "证据": text_list(decision.evidence_ids), "需求": text_list(decision.affected_requirement_ids)}
            ], "")
            for risk in decision.remaining_risks:
                st.write(risk)
            relevant = set(decision.objection_ids + decision.source_claim_ids)
            table([
                {"影响决策的发言": item.id, "角色": ACTORS[item.author], "关系": RELATIONS[item.relation],
                 "说明": item.content, "指向": text_list(item.target_ids)}
                for item in ledger.events if item.option_id == decision.selected_option
                and item.option_version == decision.option_version
                and relevant.intersection(item.target_ids)
            ], "此版本没有已登记的直接发言关联。")
    if not ledger.design_decisions:
        st.caption("设计决策尚未形成。")


def trace_view(board: Blackboard) -> None:
    st.markdown("#### 需求来源与验收条件")
    trace = board.deliberation.trace
    spec = board.engineering.requirements if board.engineering else None
    if not trace or not spec:
        st.caption("需求来源尚未生成。")
        return
    requirements = {item.id: item for item in spec.requirements}
    table([
        {"需求": link.requirement_id, "优先级": requirements[link.requirement_id].priority,
         "验收条件": requirements[link.requirement_id].acceptance,
         "来源": text_list(link.source_ids), "依据": link.rationale}
        for link in trace.links if link.requirement_id in requirements
    ], "当前规格没有可显示的来源记录。")
    if trace.unresolved_conditions:
        table([
            {"待验证条件": ref, "内容": note} for ref, note in trace.unresolved_conditions.items()
        ], "")


def render_discussion(board: Blackboard, config: RunConfig, calls: list[dict], key: str) -> None:
    ledger = board.deliberation
    st.subheader("设计论证")
    major_count = sum(1 for item in board.objections if item.severity == "major")
    verdict_badge = ""
    verdict_tone = "teal"
    subtitle = "多角色发散探索、异议审查与设计决策追踪"
    if ledger.convergence:
        verdict = ledger.convergence
        verdict_badge = "等待人工确认" if verdict.status == "HUMAN_REQUIRED" else verdict.status
        verdict_tone = "warning" if verdict.status == "HUMAN_REQUIRED" else "teal"
        subtitle = verdict.reason
    render_section_header("deliberate", "多角色设计论证", subtitle, badge=verdict_badge, tone=verdict_tone)
    if ledger.convergence and ledger.convergence.pending_ids:
        st.caption(f"待处理 {text_list(ledger.convergence.pending_ids)}")
    render_metric_strip([
        ("候选方案", str(len(board.options)), "accent"),
        ("重大异议", str(major_count), "warning" if major_count else "success"),
        ("设计决策", str(len(ledger.design_decisions)), "teal"),
        ("模型请求", str(len(calls)), "default"),
    ])
    problem, candidates, arguments, trade, trace = st.tabs(
        ["问题与矩阵", "候选与版本", "观点与异议", "权衡与决策", "需求追踪"],
    )
    with problem:
        problem_view(board)
    with candidates:
        candidate_view(board, key)
    with arguments:
        arguments_view(board, key)
    with trade:
        trade_view(board, config, key)
    with trace:
        trace_view(board)
    with st.expander("阶段预算与模型用量", icon=":material/monitoring:"):
        budget_rows = []
        for phase, tasks in PHASE_TASKS.items():
            group = [row for row in calls if row["task"].partition(":")[0] in tasks and row["status"] != "cached"]
            if phase not in config.stage_budgets and (not group or phase == "recommendation"):
                continue
            limit = config.stage_budgets.get(phase, StageBudget())
            known_tokens = sum(row["tokens"] or 0 for row in group)
            unknown = sum(row["tokens"] is None for row in group)
            budget_rows.append({
                "阶段": PHASE_LABELS[phase],
                "请求次数": f"{len(group)} / {limit.max_calls or '—'}",
                "已记录词元": f"{known_tokens:,} / {limit.max_tokens or '—'}"
                + (f"（{unknown} 次待记录）" if unknown else ""),
            })
        table(budget_rows, "暂无阶段用量记录。")

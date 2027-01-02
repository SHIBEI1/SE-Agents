from __future__ import annotations

import io
import json
import zipfile

import streamlit as st
from assignment1.assumption_review import reviewed_texts
from assignment3.observability.charts import render_chart, task_dag

from integration import acceptance
from integration.evidence_view import evidence_view
from integration.human import validate_answer
from integration.planning import (
    STATUS_NAMES,
    ScheduledTask,
    export_plan,
    fingerprint,
    schedule,
    timeline_svg,
)
from integration.reporting import export_design_spec, export_technical_report, technical_body
from integration.secret_guard import redact_secrets
from integration.spec_adapter import MARKER, design_contract, handoff_zip
from integration.task_execution import update_task
from integration.ui_theme import (
    render_metric_strip,
    render_section_header,
    render_status_pills,
)

ACTION_NAMES = {
    "start": "人工开始", "submit": "提交人工交付证据", "accept": "验收通过",
    "reject": "退回修复", "block": "报告阻塞", "unblock": "解除阻塞", "retry": "重新排队",
}
ACTIONS = {
    "pending": [], "ready": ["start", "block"], "running": ["submit", "block"],
    "review": ["accept", "reject", "block"], "blocked": ["unblock"],
    "failed": ["retry", "block"], "done": [],
}


def spec_view(spec, reviewed=None):
    st.markdown(f"#### {spec.title}")
    st.write(spec.overview)
    st.dataframe(
        [{"需求": r.id, "优先级": r.priority, "描述": r.description, "验收标准": r.acceptance}
         for r in spec.requirements], hide_index=True, width="stretch",
    )
    with st.expander("模块、接口与约束"):
        st.dataframe(
            [{"模块": m.id, "名称": m.name, "职责": m.responsibility,
              "来源需求": "、".join(m.requirement_ids)} for m in spec.modules],
            hide_index=True, width="stretch",
        )
        if spec.interfaces:
            st.dataframe(
                [{"接口": i.id, "名称": i.name, "调用方": i.source_module,
                  "被调用方": i.target_module or "外部", "约定": i.contract}
                 for i in spec.interfaces], hide_index=True, width="stretch",
            )
        for item in spec.constraints:
            st.write(f"约束：{item}")
    for i, item in enumerate(spec.assumptions, 1):
        if reviewed and reviewed.get(f"SPEC-{i}") == item:
            st.success(f"已核对表述 · {item}")
        else:
            st.warning(f"待验证假设 · {item}")


def edit_task_plan(service, run_id, engineering, request):
    tasks = {task.id: task for task in engineering.plan.tasks}

    def label(task_id):
        return f"{task_id} · {tasks[task_id].title}"

    with st.expander("编辑依赖与排期", expanded=True, icon=":material/tune:"):
        st.caption("保存后更新排期草案。确认任务计划时，以最近保存的版本为准。")
        selected = st.selectbox("要编辑的任务", list(tasks), format_func=label,
                                key=f"edit-task-{run_id}")
        task = tasks[selected]
        with st.form(f"edit-plan-{request['id']}-{selected}"):
            dependencies = st.multiselect(
                "前置任务", [task_id for task_id in tasks if task_id != selected],
                default=task.depends_on, format_func=label,
                help="所选任务全部完成后，这项任务才能开始。留空表示没有前置任务。",
            )
            hours, parallel = st.columns(2)
            estimate = hours.number_input(
                "预计工时（小时）", min_value=0.0, max_value=16.0,
                value=task.estimate_hours, step=0.25,
            )
            max_parallel = parallel.number_input(
                "最大并行任务数", min_value=1, max_value=4, value=engineering.max_parallel,
            )
            criteria_text = st.text_area(
                "完成标准（每行一项）", value="\n".join(task.done_criteria),
                max_chars=19215, help="修改完成标准后，需要重新评审并确认计划。",
            )
            submitted = st.form_submit_button("保存并重排", icon=":material/save:")
        if not submitted:
            return
        criteria = [line.strip() for line in criteria_text.splitlines() if line.strip()]
        if criteria_text == "\n".join(task.done_criteria):
            criteria = task.done_criteria
        if (dependencies == task.depends_on and estimate == task.estimate_hours
                and max_parallel == engineering.max_parallel and criteria == task.done_criteria):
            st.info("任务设置没有变化。")
            return
        answer = {
            "request_id": request["id"],
            "reason": f"已编辑 {selected} 的任务卡并重新计算甘特图。",
            "value": {
                "action": "edit_plan",
                "snapshot": request["payload"]["snapshot"],
                "edit": {"task_id": selected, "depends_on": dependencies,
                         "estimate_hours": estimate, "max_parallel": max_parallel,
                         "done_criteria": criteria if criteria != task.done_criteria else None},
            },
        }
        try:
            validate_answer(request, answer)
            result = service.execute(run_id, answer)
            if result["status"] != "waiting_input":
                raise ValueError("当前任务已离开计划确认阶段，请刷新后查看。")
        except (ValueError, RuntimeError) as exc:
            st.error(str(exc))
            return
        st.session_state.notice = "排期已保存，甘特图已更新。"
        st.rerun()


def render_evidence(board, calls, *, simulated=False):
    view = evidence_view(board, calls)
    with st.expander("可信证据与追溯", icon=":material/fact_check:"):
        labels = {"matrix": "需求与验收", "issues": "异议与裁决",
                  "scores": "重评引证", "usage": "效率与缓存"}
        for key, tab in zip(labels, st.tabs(list(labels.values())), strict=True):
            with tab:
                if key == "matrix":
                    for gap in view["gaps"]:
                        st.caption(gap)
                    st.caption("摘要来自提交记录。验收状态与文件摘要分开显示。")
                if key == "usage":
                    st.text(f"论证档位 {view['tier']} · Prompt Cache 命中率 {view['hit_rate']}")
                    if view["rationale"]:
                        st.caption(view["rationale"])
                    st.caption(("离线模拟估算。" if simulated else "") +
                               "输入、输出和缓存输入均以 Token 计。结果复用不计入模型调用。")
                if view[key]:
                    st.dataframe(view[key], hide_index=True, width="stretch")
                else:
                    st.caption(f"暂无{labels[key]}记录。")
                if key == "matrix" and board.project_result:
                    result = board.project_result
                    st.text("构建交付文件")
                    st.dataframe([{"文件": p, "SHA-256": h} for p, h in result.files.items()],
                                 hide_index=True, width="stretch")
                    if result.acceptance:
                        st.text(result.acceptance.summary)
                        st.json(result.acceptance.browser_smoke)
                        if result.acceptance.cold_start:
                            st.json(result.acceptance.cold_start, expanded=False)


def _spec_downloads(eng, board, run_id, confirmed, design_only):
    markdown = export_design_spec(eng.design, confirmed=confirmed, deliberation=board.deliberation)
    data = None
    if confirmed:
        try:
            data = json.dumps(design_contract(eng, run_id), ensure_ascii=False, indent=2)
            markdown += "\n\n## 机器可读设计规格（v0.1）" + MARKER + data + "\n```\n"
        except ValueError as error:
            st.warning(redact_secrets(f"无法导出标准规格：{error}"))
    if confirmed and design_only:
        st.success("Part-1 完成 · 可下载设计规格，直接导入 Part-2。")
    cols = st.columns(2 if data else 1)
    cols[0].download_button(
        "下载设计规格",
        redact_secrets(markdown),
        file_name="design-spec.md",
        mime="text/markdown",
        key=f"design-spec-{run_id}",
        on_click="ignore",
        icon=":material/download:",
        width="stretch",
    )
    if data:
        cols[1].download_button(
            "下载已确认设计规格 JSON",
            redact_secrets(data),
            file_name="design-spec.json",
            mime="application/json",
            key=f"design-spec-json-{run_id}",
            on_click="ignore",
            icon=":material/data_object:",
            width="stretch",
            type="primary",
        )


def _handoff_download(eng, run_id):
    try:
        package = handoff_zip(eng, run_id)
    except ValueError as error:
        st.warning(redact_secrets(f"暂不能交接：{error}"))
        return
    st.download_button(
        "下载标准交接包（ZIP）",
        package,
        file_name=f"handoff-{run_id}.zip",
        mime="application/zip",
        key=f"handoff-{run_id}",
        on_click="ignore",
        icon=":material/folder_zip:",
        type="primary",
    )
    st.caption("交接包包含当前计划与执行快照。全部任务通过人工验收并具备所需证据后才标记为就绪。")


def render_engineering(service, run_id, board, dispatch_task, *, live=False, request=None):
    if not live:
        render_evidence(board, service.store.call_log(run_id, include_cached=True),
                        simulated=service.config(run_id).mode == "mock")
    engineering = board.engineering
    if engineering is None or board.project_build:
        return
    run = service.store.run(run_id)
    _render_specifications(service, run_id, board, run, live)
    if engineering.plan is None:
        return
    approved = engineering.plan_approval == fingerprint(engineering.plan)
    plan_status, needs_revision = _plan_status(engineering, run, request, approved)
    st.subheader("开发任务与执行编排")
    rows = schedule(engineering.plan, engineering.max_parallel)
    total = max(row["planned_finish"] for row in rows)
    plan_badge = "已确认" if approved else ("待修订" if needs_revision else "待确认")
    plan_tone = "success" if approved else ("danger" if needs_revision else "warning")
    render_section_header("orchestrate", "任务计划与执行排期", plan_status, badge=plan_badge, tone=plan_tone)
    render_metric_strip([
        ("任务总数", str(len(engineering.plan.tasks)), "accent"),
        ("最大并行", f"{engineering.max_parallel} 路", "teal"),
        ("预计总工期", f"{total:.4g} 小时", "default"),
        ("计划状态", plan_badge, plan_tone),
    ])
    if repair := next((decision for decision in reversed(board.decisions)
                       if decision.kind == "plan_repair"), None):
        st.info(f"Agent 已修订草案。{repair.reason}")
    approval_slot = None
    if not live and not approved and request and request["kind"] == "plan_confirm":
        if board.stop_reason and request["payload"].get("approval_blocked"):
            st.warning(board.stop_reason)
        edit_task_plan(service, run_id, engineering, request)
        approval_slot = st.container()
    st.dataframe(
        [{"任务": t.id, "工作项": t.title, "负责人": t.owner, "类型": t.kind,
          "来源需求": "、".join(t.requirement_ids), "模块": "、".join(t.module_ids),
          "前置依赖": "、".join(t.depends_on) or "无",
          "预计小时": t.estimate_hours, "完成标准": " / ".join(t.done_criteria)}
         for t in engineering.plan.tasks], hide_index=True, width="stretch",
    )
    if engineering.plan_review:
        for finding in engineering.plan_review.findings:
            display = st.error if finding.severity == "major" else st.info
            display(f"{finding.task_id or '整体计划'}：{finding.issue}")
    time_tab, graph_tab, board_tab, export_tab = st.tabs(
        ["执行批次与时间", "任务依赖图", "执行看板", "追溯与导出"]
    )
    with graph_tab:
        render_chart(task_dag(engineering))
        st.caption("青色粗框为仅按依赖和工时计算的关键路径任务。")
    with time_tab:
        st.markdown(f"**预计总工期 {total:.4g} 小时**")
        render_chart(timeline_svg(engineering))
        st.caption("浅色条表示计划工时，青色底标记关键路径。下方色带表示执行状态。悬停查看负责人、依赖和完成标准。")
        st.dataframe(
            [{"任务": r["task_id"], "批次": r["batch"],
              "预计开始（小时）": r["planned_start"], "预计完成（小时）": r["planned_finish"]}
             for r in sorted(rows, key=lambda row: (row["batch"], row["task_id"]))],
            hide_index=True, width="stretch",
        )
    with board_tab:
        if not approved or not engineering.tasks:
            st.info(plan_status if needs_revision else "确认任务计划后，编排器会解锁首批任务。")
        else:
            render_board(service, run_id, board, dispatch_task, live)
    with export_tab:
        _render_exports(board, run_id, rows, approved, live)
    return approval_slot


def _render_specifications(service, run_id, board, run, live):
    engineering = board.engineering
    if engineering.requirements:
        req_confirmed = engineering.requirements_approval == fingerprint(engineering.requirements)
        with st.expander(
            "需求规格与确认记录",
            expanded=engineering.design is None,
            icon=":material/checklist:",
        ):
            spec_view(engineering.requirements, reviewed_texts(board, engineering.requirements))
            render_status_pills([
                ("需求基线", "已确认" if req_confirmed else "待确认",
                 "success" if req_confirmed else "warning"),
                ("需求条目", str(len(engineering.requirements.requirements)), "accent"),
            ])
            if board.deliberation and board.deliberation.trace:
                st.table([
                    {"需求": item.requirement_id, "来源": "、".join(item.source_ids), "依据": item.rationale}
                    for item in board.deliberation.trace.links
                ])
                for decision in board.deliberation.design_decisions:
                    if decision.status == "approved":
                        st.write(f"{decision.id} · {decision.title} · v{decision.option_version}")
                        st.caption(decision.rationale)
    if engineering.design:
        spec = engineering.design
        confirmed = engineering.design_approval == fingerprint(spec)
        status = "已确认" if confirmed else "待确认"
        render_section_header(
            "layers",
            spec.title,
            "技术设计规格与模块接口定义",
            badge=f"设计规格{status}",
            tone="success" if confirmed else "warning",
        )
        render_metric_strip([
            ("需求条目", str(len(spec.requirements)), "accent"),
            ("功能模块", str(len(spec.modules)), "teal"),
            ("接口定义", str(len(spec.interfaces)), "default"),
            ("规格状态", status, "success" if confirmed else "warning"),
        ])
        if not live:
            _spec_downloads(engineering, board, run_id, confirmed, service.config(run_id).stop_after_design)
        with st.expander("设计规格", expanded=engineering.plan is None, icon=":material/architecture:"):
            spec_view(spec, reviewed_texts(board, spec))
    if board.technical_report:
        if not live:
            st.download_button(
                "下载详细技术报告",
                export_technical_report(board, run["name"]),
                file_name="technical-report.md",
                mime="text/markdown",
                key=f"technical-report-{run_id}",
                on_click="ignore",
                icon=":material/description:",
            )
        with st.expander("查看完整技术报告", icon=":material/article:"):
            for title, body in board.technical_report.sections.items():
                st.markdown(f"### {title}\n\n{technical_body(title, body)}")
    if engineering.design or engineering.requirements:
        st.download_button("下载需求追踪矩阵 JSON",
                           redact_secrets(json.dumps(acceptance.trace_matrix(board), ensure_ascii=False, indent=2)),
                           file_name="trace-matrix.json", mime="application/json", key=f"trace-json-{run_id}")
        if not engineering.plan:
            st.download_button("下载需求追踪矩阵 Markdown", acceptance.render_markdown(engineering, board=board),
                               file_name="trace-matrix.md", key=f"trace-md-{run_id}")


def _plan_status(engineering, run, request, approved):
    failed = run["status"] == "failed" and run["stage"] in {"task_decompose", "plan_review", "plan_repair"}
    blocked = engineering.plan_review and any(
        finding.severity == "major" for finding in engineering.plan_review.findings
    )
    if approved:
        plan_status = "计划已确认，任务可按依赖启动。"
    elif failed:
        plan_status = "当前显示上一次保存的草案，继续任务后会重新生成或评审。"
    elif blocked:
        plan_status = "计划还有重大评审问题，修改并通过复核后才能启动任务。"
    elif engineering.plan_review is None and request and request["kind"] == "plan_confirm":
        plan_status = "已保存排期草案，确认时将先独立复核。"
    else:
        plan_status = "当前计划等待评审或确认。"
    return plan_status, bool(failed or blocked)


def _render_exports(board, run_id, rows, approved, live):
    engineering = board.engineering
    if approved and not live:
        _handoff_download(engineering, run_id)
    acceptance_view = acceptance.trace_matrix(board)
    st.markdown("**需求—设计—任务—测试验收矩阵**")
    if acceptance_view["planned"]:
        st.caption(
            "验收任务（测试或人工验收）全部通过才算该需求已验收；"
            "仅生成代码不算验收完成。"
        )
        st.dataframe(
            [{"需求": f"{row['requirement_id']} {row['description']}",
              "来源": "、".join(row["source_ids"]), "人工确认规格": row["user_confirmed"],
              "验收条件": row["acceptance"], "用例": "、".join(c["id"] for c in row["test_cases"]),
              "优先级": row["priority"], "模块": "、".join(row["modules"]) or "无",
              "开发任务": "、".join(row["development_tasks"]) or "无",
              "验收任务": "；".join(
                  f"{item['id']}（{item['status_label']}）"
                  for item in row["verification_tasks"]) or "无",
              "验收状态": row["state_label"],
              "验收证据": "；".join(row["evidence"]) or "无"}
             for row in acceptance_view["rows"]],
            hide_index=True, width="stretch",
        )
        summary = acceptance_view["summary"]
        st.caption("验收进度：" + "；".join(
            f"{acceptance.STATE_LABELS[key]} {summary[key]}"
            for key in acceptance.STATE_LABELS if summary[key]
        ) + f"（共 {summary['total']} 条需求）。")
        for gap in acceptance_view["gaps"]:
            st.warning(gap)
    else:
        st.info(acceptance_view["gaps"][0])
    current = engineering.model_copy(
        update={"schedule_rows": [ScheduledTask.model_validate(row) for row in rows]}
    )
    has_deliverables = any(p.output for p in engineering.tasks.values())
    ex_cols = st.columns(4 if has_deliverables else 3)
    ex_cols[0].download_button(
        "下载任务计划 JSON", redact_secrets(current.model_dump_json(indent=2)),
        file_name="development-plan.json", mime="application/json",
        key=f"plan-json-{run_id}", icon=":material/data_object:", width="stretch",
    )
    ex_cols[1].download_button(
        "下载任务与编排说明", export_plan(engineering), file_name="development-plan.md",
        mime="text/markdown", key=f"plan-md-{run_id}",
        icon=":material/description:", width="stretch",
    )
    ex_cols[2].download_button(
        "下载需求验收矩阵", acceptance.render_markdown(engineering, board=board),
        file_name="acceptance-matrix.md", mime="text/markdown",
        key=f"acceptance-md-{run_id}", icon=":material/fact_check:", width="stretch",
    )
    if has_deliverables:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            for task_id, progress in engineering.tasks.items():
                if progress.output:
                    for item in progress.output.files:
                        z.writestr(f"{task_id}/{item.path}", redact_secrets(item.content))
        ex_cols[3].download_button(
            "下载分任务交付物", archive.getvalue(), file_name="task-deliverables.zip",
            mime="application/zip", key=f"deliverables-{run_id}",
            icon=":material/folder_zip:", width="stretch",
        )


def render_board(service, run_id, board, dispatch_task, live):
    engineering = board.engineering
    st.caption("执行 Agent 生成交付物并经独立静态检查后进入待验收。人工运行或走查后提交证据并签收。")
    counts = {key: 0 for key in STATUS_NAMES}
    for task in engineering.plan.tasks:
        st_key = engineering.tasks[task.id].status
        counts[st_key] = counts.get(st_key, 0) + 1
    pill_tones = {
        "done": "success",
        "review": "warning",
        "running": "accent",
        "ready": "teal",
        "blocked": "danger",
        "failed": "danger",
        "pending": "default",
    }
    pills = [
        (STATUS_NAMES[k], str(v), pill_tones[k])
        for k, v in counts.items()
        if v > 0
    ]
    if pills:
        render_status_pills(pills)
    st.dataframe(
        [{"任务": t.id, "工作项": t.title, "状态": STATUS_NAMES[engineering.tasks[t.id].status],
          "尝试次数": engineering.tasks[t.id].attempts,
          "阻塞或操作依据": engineering.tasks[t.id].reason}
         for t in engineering.plan.tasks], hide_index=True, width="stretch",
    )
    if live:
        return
    run = service.store.run(run_id)
    cancelled = run["status"] == "cancelled"
    selected = st.selectbox("选择任务", [t.id for t in engineering.plan.tasks], key=f"task-{run_id}")
    task = next(t for t in engineering.plan.tasks if t.id == selected)
    progress = engineering.tasks[selected]
    with st.container(border=True):
        st.markdown(f"**{task.id} · {task.title}**")
        render_status_pills([
            ("状态", STATUS_NAMES[progress.status], pill_tones.get(progress.status, "default")),
            ("负责人", task.owner, "default"),
            ("类型", task.kind, "teal"),
        ])
        for criterion in task.done_criteria:
            st.write(f"- {criterion}")
        if progress.output:
            st.write(progress.output.summary)
            for item in progress.output.files:
                with st.expander(item.path, icon=":material/code:"):
                    st.code(item.content)
            st.caption("Agent 提交的证据说明")
            for item in progress.output.evidence:
                st.write(item)
        for finding in progress.review_findings:
            st.error(f"独立审查意见：{finding}")
        if task.kind != "human" and progress.status == "ready":
            if progress.attempts >= 3:
                st.warning("Agent 已达到三次执行上限，请通过人工操作交付并验收。")
            if st.button(
                "执行此任务",
                key=f"execute-{run_id}-{selected}",
                type="primary",
                icon=":material/play_arrow:",
                disabled=cancelled or progress.attempts >= 3,
            ):
                dispatch_task(run_id, run["revision"], selected)
    _task_actions(service, run_id, run, selected, progress, cancelled)
    if engineering.events:
        with st.expander("任务事件记录", icon=":material/history:"):
            st.dataframe(
                [{"序号": e.sequence, "任务": e.task_id, "操作": e.action,
                  "原状态": e.from_status, "新状态": e.to_status, "执行者": e.actor,
                  "依据": e.reason} for e in engineering.events],
                hide_index=True, width="stretch",
            )


def _task_actions(service, run_id, run, selected, progress, cancelled):
    choices = ACTIONS[progress.status]
    if progress.status == "failed":
        choices = ["retry"]
    if choices:
        with st.form(f"task-operation-{run_id}-{selected}-{run['revision']}"):
            action = st.selectbox("任务操作", choices, format_func=ACTION_NAMES.get)
            evidence = st.text_area("交付证据、验收结果或处理依据")
            checked = st.checkbox("验收通过时，我已逐条核对完成标准并确认所填证据")
            submitted = st.form_submit_button(
                "提交操作",
                icon=":material/send:",
                disabled=cancelled,
            )
        if submitted:
            try:
                if action == "accept" and not checked:
                    raise ValueError("验收通过前请逐条核对完成标准。")
                update_task(service, run_id, run["revision"], selected, action, evidence)
            except (ValueError, RuntimeError) as exc:
                st.error(str(exc))
            else:
                st.rerun()

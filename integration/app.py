from __future__ import annotations

import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import streamlit as st
from assignment1 import deliberation as rules
from assignment1 import funnel
from assignment1.chat import question_text
from assignment1.discussion_ui import render_discussion
from assignment3.observability.panel_ui import render_panel
from dotenv import load_dotenv

from integration.budgets import PHASE_LABELS, optional_limits
from integration.demo_sessions import load_demo_sessions
from integration.engineering_ui import render_engineering
from integration.human import APPROVAL_QUESTIONS, DEVELOPMENT_QUESTIONS, validate_answer
from integration.models import configured_model
from integration.presentation import (
    CALL_STATUS,
    EVIDENCE,
    ISSUE_KIND,
    ISSUE_STATUS,
    SIGNOFF,
    STAGES,
    STANCE,
    STATUS,
    decision_text,
    ranking_rows,
    zh,
)
from integration.reporting import export_json, export_markdown, technical_body
from integration.schemas import DIMENSIONS, ROLE_NAMES, DesignReference
from integration.secret_guard import redact_secrets
from integration.service import Busy, Service
from integration.task_execution import execute_task
from integration.ui_theme import (
    FAVICON_SVG,
    inject_theme_system,
    render_metric_strip,
    render_section_header,
    render_sidebar_brand,
    render_sidebar_section_label,
    render_status_pills,
    render_task_header,
    render_theme_switcher,
    render_welcome_hero,
)
from integration.workflow import saved_critiques

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
st.set_page_config(
    page_title="SE-Agents · 软件开发工作台",
    page_icon=FAVICON_SVG,
    layout="wide",
    initial_sidebar_state=296,
)
inject_theme_system()


@st.cache_resource
def get_workspace(data_dir: str, *, load_examples: bool):
    service = Service(Path(data_dir))
    if load_examples:
        load_demo_sessions(service.store)
    return service, ThreadPoolExecutor(max_workers=1)


custom_data_dir = os.environ.get("SE_AGENTS_DATA_DIR")
service, pool = get_workspace(
    custom_data_dir if custom_data_dir is not None else str(ROOT / "data"),
    load_examples=custom_data_dir is None,
)

def remember_new_task_setting(key: str) -> None:
    st.session_state[f"saved-{key}"] = st.session_state[key]


def new_task_settings() -> tuple[str, int, bool, bool, bool]:
    with st.expander("更多设置", icon=":material/tune:"):
        name = st.text_input("任务名称（选填）", max_chars=60)
        st.selectbox("论证档位", ["auto", "direct", "modular", "deliberate"], key="tier",
                     format_func={"auto": "自动", "direct": "轻量", "modular": "模块化",
                                  "deliberate": "完整研讨"}.get)
        parallel = st.number_input(
            "最大并行任务数", min_value=1, max_value=4,
            value=st.session_state.get("saved-max-parallel-tasks", 2), step=1,
            key="max-parallel-tasks",
            on_change=remember_new_task_setting, args=("max-parallel-tasks",),
        )
        autonomous_intake = st.checkbox(
            "自主补全首版范围",
            value=st.session_state.get("saved-autonomous-intake", True),
            key="autonomous-intake",
            on_change=remember_new_task_setting, args=("autonomous-intake",),
            help="开启后，系统补全可合理推断的范围，汇总供你确认。需要你决定产品方向时会单独询问。",
        )
        human_funnel = st.checkbox(
            "人工引导漏斗",
            value=st.session_state.get("saved-human-funnel", True),
            key="human-funnel",
            on_change=remember_new_task_setting, args=("human-funnel",),
            help="开启后，在方向筛选、方案选择、关键取舍三处请你决策；已确认的范围会被锁定，后续讨论不得推翻。",
        )
        condition_attestation = st.checkbox(
            "人工书面确认待验证条件",
            value=st.session_state.get("saved-condition-attestation", True),
            key="condition-attestation",
            on_change=remember_new_task_setting, args=("condition-attestation",),
            help="条件性规格批准后，流程会停下请你逐条写明数据来源/授权的书面依据并签署确认人；"
                 "确认作为证据交独立复核，不跳过门禁。",
        )
    return name, int(parallel), autonomous_intake, human_funnel, condition_attestation


def render_panel_content(run, board, *, live: bool = False) -> None:
    actions = {
        "stop": service.store.request_cancel,
        "budget": schedule_budget_resume,
        "resume": schedule,
        "task": schedule_task,
    }
    render_panel(service, run, board, actions, live=live)


def build_panel(run: dict | None = None, board=None, *, live: bool = False) -> None:
    opened = st.session_state.get("build-panel-open", False)
    with st.container(key="build-panel-toggle"):
        if st.button(
            "收起观测" if opened else "可观测面板",
            icon=":material/right_panel_close:" if opened else ":material/right_panel_open:",
            key="toggle-build-panel",
        ):
            st.session_state["build-panel-open"] = not opened
            st.rerun()
    if not opened:
        return
    with st.container(key="build-panel"):
        st.html(Path(__file__).with_name("build_panel_resize.html"), unsafe_allow_javascript=True)
        with st.container(key="build-panel-body"):
            if board is None:
                st.caption("发送软件想法或打开一条历史会话，即可查看流程图。")
            else:
                render_panel_content(run, board, live=live)


def schedule(run_id: str, chat: tuple[str, str] | None = None) -> None:
    st.session_state.next_task = run_id
    st.session_state.active_task = run_id
    st.session_state.pending_chat = chat
    st.session_state.work = pool.submit(service.execute, run_id, chat=chat)
    st.rerun()


def schedule_task(run_id: str, revision: int, task_id: str) -> None:
    st.session_state.next_task = run_id
    st.session_state.active_task = run_id
    st.session_state.pending_chat = None
    st.session_state.work = pool.submit(execute_task, service, run_id, revision, task_id)
    st.rerun()


def schedule_approval(run_id: str, request: dict, value: dict, reason: str) -> None:
    st.session_state.next_task = run_id
    st.session_state.active_task = run_id
    st.session_state.pending_chat = None
    answer = {"request_id": request["id"], "value": value, "reason": reason}
    st.session_state.work = pool.submit(service.execute, run_id, answer)
    st.rerun()


def schedule_budget_resume(run_id: str, revision: int, limit: int | None = None) -> None:
    st.session_state.next_task = run_id
    st.session_state.active_task = run_id
    st.session_state.pending_chat = None
    st.session_state.work = pool.submit(
        service.execute, run_id, budget_revision=revision, resume_limit=limit,
    )
    st.rerun()


def activity_panel(run: dict, *, live: bool = False) -> None:
    elapsed = (
        run["elapsed"] + max(0, time.time() - run["started"]) if run["started"] else run["elapsed"]
    )
    minutes, seconds = divmod(int(elapsed), 60)
    duration = f"{minutes} 分 {seconds} 秒" if minutes else f"{seconds} 秒"
    events = service.store.activities(run["id"])
    calls = service.store.call_log(run["id"])
    if not events and not calls and not live:
        return
    stage = f" · {STAGES.get(run['stage'], '准备中')}" if live else ""
    st.caption(f"{'已运行' if live else '用时'} {duration}{stage}")
    key = f"activity-{run['id']}"
    saved = f"{key}-expanded"
    if key not in st.session_state and saved in st.session_state:
        st.session_state[key] = st.session_state[saved]

    def remember_activity_state() -> None:
        st.session_state[saved] = st.session_state[key]

    panel = st.expander(
        "活动记录",
        key=key,
        on_change=remember_activity_state,
        icon=":material/timeline:",
    )
    if not panel.open:
        return
    with panel:
        for item in reversed(events[-20:] if live else events):
            stamp = time.strftime("%H:%M:%S", time.localtime(item["created"]))
            spent = f" · {item['elapsed']:.1f} 秒" if item["elapsed"] is not None else ""
            st.text(f"{stamp}  {item['detail']}{spent}")
        if calls:
            st.caption(f"模型请求 {len(calls)} 次")
            for call in reversed(calls[-3:] if live else calls):
                stage = STAGES.get(call["task"].split(":")[0], "模型请求")
                status = CALL_STATUS.get(call["status"], "已结束")
                spent = f" · {call['elapsed']:.1f} 秒" if call["elapsed"] is not None else ""
                st.text(f"{stage} · {status}{spent}")


@st.fragment(run_every="1s")
def running(run_id: str) -> None:
    run = service.store.run(run_id)
    future = st.session_state.get("work")
    if (future is not None and future.done()) or (future is None and run["status"] != "running"):
        st.rerun()
    board = service.store.board(run_id, run["revision"])
    if run["stage"] == "requirements_spec":
        st.caption(service.store.live_spec_progress(run_id) or "正在整理需求规格，等待模型响应…")
    if board.project_build:
        if run["cancel"]:
            st.caption("正在停止构建")
        elif run["stage"] == "project_review":
            latest = next((a for a in reversed(service.store.activities(run_id)) if a["kind"] == "review"), None)
            if latest:
                st.caption(latest["detail"])
        elif run["stage"] == "project_file":
            latest_file = next((
                event for event in reversed(service.store.activities(run_id))
                if event["kind"] in {"file", "file_repair"}
            ), None)
            if latest_file and latest_file["state"] == "running":
                action = "正在修订" if latest_file["kind"] == "file_repair" else "正在生成"
                st.caption(f"{action} {latest_file['subject']}")
        activity_panel(run, live=True)
    else:
        activity_panel(run, live=True)
        render_engineering(service, run_id, board, schedule_task, live=True)
    if st.button(
        "停止构建" if board.project_build else "停止任务",
        key=f"cancel-{run_id}",
        disabled=bool(run["cancel"]),
        icon=":material/stop_circle:",
    ):
        service.store.request_cancel(run_id)
        st.rerun()


def confirm_delete(run_id: str, name: str) -> None:
    st.warning(f"删除「{name}」及其论证记录？删除后无法恢复。")
    delete, cancel = st.columns(2)
    if delete.button("确认删除", key=f"confirm-delete-{run_id}", type="primary"):
        try:
            service.delete_run(run_id)
        except (ValueError, Busy) as exc:
            st.error(str(exc))
        else:
            st.session_state.pop("confirm_task", None)
            st.session_state.next_task = None
            st.session_state.notice = "任务已删除。"
            st.rerun()
    if cancel.button("返回", key=f"keep-{run_id}"):
        st.session_state.pop("confirm_task", None)
        st.rerun()


def task_controls(run_id: str, run: dict) -> None:
    if run["status"] == "running":
        return
    with st.expander("管理任务", icon=":material/settings:"):
        with st.form(f"rename-{run_id}"):
            name = st.text_input("任务名称", value=run["name"], max_chars=60)
            submitted = st.form_submit_button("保存名称")
        if submitted:
            try:
                service.store.rename(run_id, name)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.notice = "任务名称已更新。"
                st.rerun()
        if st.button("删除任务", key=f"delete-{run_id}"):
            st.session_state.confirm_task = run_id
        if st.session_state.get("confirm_task") == run_id:
            confirm_delete(run_id, run["name"])


def message(kind: str, text: str) -> None:
    user = kind == "user"
    with st.chat_message(
        "你" if user else "开发助手", avatar=":material/person:" if user else ":material/terminal:"
    ):
        st.markdown(text)


def read_design_reference(upload) -> DesignReference | None:
    if upload is None:
        return None
    if upload.size > 1_048_576:
        raise ValueError("文件超过 1 兆字节。")
    name = upload.name
    extension = Path(name).suffix.lower()
    try:
        content = upload.getvalue().decode("utf-8-sig").strip()
    except UnicodeError as exc:
        raise ValueError("无法读取设计规格，请将文件保存为 UTF-8 后重试。") from exc
    if not 1 <= len(content) <= 60_000:
        raise ValueError("设计规格须包含 1 到 60,000 个字符。")
    if extension == ".json":
        try:
            spec = json.loads(content)
        except (ValueError, RecursionError) as exc:
            raise ValueError("无法读取 JSON 设计规格，请检查文件格式。") from exc
        if not isinstance(spec, dict) or not spec:
            raise ValueError("JSON 设计规格须包含一个非空对象。")
    return DesignReference(name=name, text=content)


def show_cost(estimate):
    st.markdown("**模型用量核对**")
    st.caption(" → ".join(estimate["stages"]))
    st.write(" · ".join(f"{ROLE_NAMES[r]}（{estimate['models'][r]}）" for r in estimate["roles"]))
    st.caption("默认不设累计请求、Token 或运行时间上限。按服务商实际用量计费。")


def budget_inputs(scope):
    with st.container():
        st.markdown("**可选用量限制与费用估算**")
        st.caption("各项填 0 表示不启用。规划和构建分别计量。请使用所有模型中最高的输入或输出单价。")
        tokens = st.number_input("累计 Token 上限", min_value=0, value=0, key=f"{scope}-tokens")
        price = st.number_input("每百万 Token 估算单价（元）", min_value=0.0, value=0.0,
                                format="%.4f", key=f"{scope}-price")
        amount = st.number_input("估算费用上限（元）", min_value=0.0, value=0.0, key=f"{scope}-amount")
        st.caption("费用按填写的单价折算为 Token 上限，与直接设置的上限取较小值。实际账单以服务商为准。")
        limits = optional_limits(tokens, price, amount)
        if limits["max_tokens"]:
            st.caption(f"本次累计上限为 {limits['max_tokens']:,} Token，达到后暂停并保存进度。")
        return limits


def _workflow_entry():
    modes = {
        "完整流程": "full",
        "仅作业一（产出设计规格）": "design",
        "作业二（导入 Design Spec 拆解编排）": "planning",
    }
    selected = st.radio(
        "工作流入口",
        list(modes),
        horizontal=True,
        key="workflow-entry",
        on_change=lambda: st.session_state.pop("pending_idea", None),
    )
    return modes[selected]


def _submission(submission, mode):
    upload = submission.files[0] if submission.files else None
    reference = read_design_reference(upload)
    idea = (submission.text or "").strip()
    if mode == "planning" and not reference and not idea:
        raise ValueError("请上传设计规格或粘贴规格正文。")
    if mode == "planning" and reference and idea:
        raise ValueError("请选择上传文件或粘贴设计规格中的一种，以免忽略输入。")
    if mode != "planning" and reference and not idea:
        idea = f"根据《{reference.name}》设计项目"
    return idea, reference


def new_chat(
    name: str, parallel: int, autonomous_intake: bool, human_funnel: bool = False,
    condition_attestation: bool = False,
) -> None:
    mode = _workflow_entry()
    config = None
    model_error = None
    try:
        config = configured_model()
        config = config.model_copy(update={
            "workflow_mode": "planning" if mode == "planning" else "full",
            "stop_after_design": mode == "design", "max_parallel_tasks": parallel,
            "deliberation_tier": st.session_state.get("tier", "auto"),
            "chat_mode": True, **budget_inputs("new"), "max_output_tokens": 8192,
            "autonomous_intake": bool(autonomous_intake),
            "human_funnel": bool(human_funnel),
            "condition_attestation": bool(condition_attestation),
        })
    except ValueError as exc:
        config = None
        model_error = str(exc)
    render_welcome_hero(config.model if config else None)
    if model_error:
        st.warning(model_error)
    if mode == "planning":
        st.caption("上传 JSON / Markdown 或粘贴规格。标准规格直接进入确认，普通文本由模型整理后确认。")
    elif mode == "design":
        st.caption("确认设计后结束，下载设计规格 JSON 和 Markdown。")
    submission = st.chat_input(
        "上传或粘贴设计规格" if mode == "planning" else "输入软件想法，可附上设计规格",
        key="new_idea", max_chars=60000 if mode == "planning" else 10000,
        accept_file=True, file_type=["txt", "md", "json"], max_upload_size=1,
        disabled=config is None,
    )
    if config is None:
        return
    try:
        if submission:
            st.session_state.pending_idea = _submission(submission, mode)
        if "pending_idea" not in st.session_state:
            return
        idea, reference = st.session_state.pending_idea
        if config.mode != "mock":
            st.text(idea[:200] or "仅使用附件")
            if reference:
                st.caption(reference.name)
            preview = config.model_copy(update={"human_funnel": False}) if reference else config
            show_cost(service.estimate_stage_cost(None, "start", config=preview))
            if st.button("取消本次启动"):
                del st.session_state.pending_idea
                st.rerun()
            if not st.button("确认用量并启动", type="primary", key=f"confirm-usage-{config.model}-{preview.uses_funnel}"):
                return
        identifier = service.create(idea, config, name=name, design_reference=reference)
        del st.session_state.pending_idea
        schedule(identifier)
    except ValueError as exc:
        st.error(zh(redact_secrets(str(exc))))


def details(run_id: str, board, config, calls: list[dict]) -> None:
    if board.deliberation:
        render_discussion(board, config, calls, f"discussion-{run_id}")
        return
    _candidate_details(board, config)
    _evidence_details(run_id, board)
    _process_details(run_id, board, calls)


def _candidate_details(board, config):
    with st.expander("候选与评分", icon=":material/analytics:"):
        if board.scores:
            st.table(ranking_rows(rules.rankings(board, config.weights)))
        for option in board.options:
            st.markdown(f"**{zh(option.title)}**")
            st.write(zh(option.approach))
            for claim in board.claims:
                if claim.id in option.claim_ids:
                    st.caption(f"{ROLE_NAMES[claim.author]} · {zh(claim.rationale)}")
            for role, card in board.scores.items():
                for row in card.assessments:
                    if row.option_id == option.id:
                        grades = " · ".join(
                            f"{DIMENSIONS[key]} {score if score is not None else '待核查'}"
                            for key, score in row.scores.model_dump().items()
                        )
                        st.caption(f"{ROLE_NAMES[role]} · {STANCE[row.stance]} · {grades}")
                        st.caption(zh(row.rationale))


def _evidence_details(run_id, board):
    with st.expander("分歧与证据", icon=":material/fact_check:"):
        if not board.critiques:
            saved = (
                saved_critiques(service.store, run_id, rules.critique_input(board))
                if board.shortlist and board.frame
                else {}
            )
            if saved:
                st.caption(f"{len(saved)} 位专家已通过校验，以下意见待汇总。")
                for role, review in saved.items():
                    for issue in review.objections:
                        st.write(
                            f"{ROLE_NAMES[role]} · {zh(issue.option_id)} · {ISSUE_KIND[issue.kind]}"
                        )
                        st.caption(zh(f"{issue.reason} · {issue.action}"))
                if not any(review.objections for review in saved.values()):
                    st.caption("已通过的审查暂未提出异议。")
            else:
                st.caption("专家审查尚未完成，暂时没有可显示的异议。")
        elif not board.objections:
            st.caption("专家审查已完成，未提出异议。")
        for issue in board.objections:
            st.write(
                f"{zh(issue.option_id)} · {ISSUE_KIND[issue.kind]} · {ISSUE_STATUS[issue.status]}"
            )
            st.caption(zh(f"{issue.reason} · {issue.action}"))
            if issue.transitions:
                transition = issue.transitions[-1]
                actor = ROLE_NAMES.get(transition.actor, transition.actor)
                st.caption(f"v{transition.option_version} · {actor} · {transition.rationale}")
        for evidence in board.evidence:
            st.write(f"{EVIDENCE[evidence.judgment]} · {evidence.source}")
            st.caption(zh(evidence.excerpt))
        if not board.evidence:
            st.caption("暂无用户补充的核查材料。")


def _process_details(run_id, board, calls):
    with st.expander("过程记录", icon=":material/history:"):
        stages = [STAGES.get(row["stage"], "任务更新") for row in service.store.revisions(run_id)]
        st.caption(" → ".join(stages))
        for decision in board.decisions:
            st.write(f"{STAGES[decision.kind]} · {decision_text(decision)}")
        st.caption(f"模型请求 {len(calls)} 次")
        if calls:
            st.table(
                [
                    {
                        "阶段": STAGES.get(row["task"].split(":")[0], "模型分析"),
                        "角色": ROLE_NAMES.get(row["role"], "专家"),
                        "结果": CALL_STATUS.get(row["status"], "状态未知"),
                        "校验详情": row["diagnostic"] or "—",
                    }
                    for row in calls
                ]
            )


future = st.session_state.get("work")
if future is not None and future.done():
    st.session_state.pop("work")
    st.session_state.pop("pending_chat", None)
    try:
        future.result()
    except (ValueError, Busy) as exc:
        st.error(zh(str(exc)))
    except Exception:
        st.error("任务未能继续，请稍后恢复。")
active = st.session_state.get("work") is not None

def _task_icon(task: dict, selected: str | None) -> str:
    if task["id"] == selected:
        return ":material/folder_open:"
    return {
        "running": ":material/sync:",
        "waiting_input": ":material/pending_actions:",
        "completed": ":material/check_circle:",
        "partial": ":material/published_with_changes:",
        "failed": ":material/error_outline:",
    }.get(task.get("status", ""), ":material/chat_bubble_outline:")


with st.sidebar:
    render_sidebar_brand()
    history = {row["id"]: row for row in service.store.list_runs()}
    if st.button(
        "新建任务",
        icon=":material/add:",
        type="primary",
        width="stretch",
        disabled=active,
    ):
        st.session_state.next_task = None
        st.rerun()
    if "next_task" in st.session_state:
        st.session_state.task_selection = st.session_state.pop("next_task")
    if st.session_state.get("task_selection") not in history:
        st.session_state.task_selection = None
    selected = st.session_state.task_selection
    render_sidebar_section_label("历史任务", len(history))
    search = st.text_input("搜索任务", placeholder="搜索任务名称...", label_visibility="collapsed")
    for task_id, task in history.items():
        if search.strip().casefold() not in task["name"].casefold():
            continue
        if st.button(
            task["name"],
            key=f"select-{task_id}",
            width="stretch",
            disabled=active,
            type="secondary" if task_id == selected else "tertiary",
            icon=_task_icon(task, selected),
        ):
            st.session_state.next_task = task_id
            st.rerun()
    if selected is None:
        name, parallel, autonomous_intake, human_funnel, condition_attestation = new_task_settings()
    render_theme_switcher()

if notice := st.session_state.pop("notice", None):
    st.success(notice)
if st.session_state.get("last_opened_task") != selected:
    st.session_state.pop("confirm_task", None)
    st.session_state.last_opened_task = selected

if active:
    selected = st.session_state.active_task
if selected is None:
    build_panel()
    new_chat(name, parallel, autonomous_intake, human_funnel, condition_attestation)
    st.stop()

run_id = selected
run = service.store.run(run_id)
retry_panel = False
board = service.store.board(run_id, run["revision"])
config = service.config(run_id)
build_panel(run, board, live=active or run["status"] == "running")
status = "构建中" if board.project_build and run["status"] == "running" else STATUS[run["status"]]
render_task_header(run, board, config, status)
if not active:
    task_controls(run_id, run)
    if run["status"] == "failed" and config.mode != "mock":
        with st.container(border=True):
            st.error(zh(redact_secrets(run["error"] or "执行失败")))
            calls = service.store.call_log(run_id)
            failed = next((c for c in reversed(calls) if c["task"].startswith(run["stage"] + ":")), None)
            if "已阻止发送" in (run["error"] or ""):
                retry_panel = True
                st.warning("本次在发送前已停止。提高输出上限无法缩短输入，若整理后仍超限，请返回确认点调整范围。")
                if st.button("重新整理输入并继续", key=f"compact-{run_id}"):
                    schedule(run_id)
            elif failed and failed["status"] in {"invalid_output", "unknown", "rejected"} and run["stage"] != "scope_repair":
                retry_panel = True
                task = failed["task"]
                batch = [c for c in calls if c["task"] == task]
                diagnostic = redact_secrets(failed["diagnostic"] or run["error"] or "")
                spec = run["stage"] == "requirements_spec"
                timeout_failure = spec and ("超时" in diagnostic or diagnostic in {"状态码 408", "状态码 504"})
                elapsed = sum(c["elapsed"] or 0 for c in batch)
                key = f"{run_id}-{config.recovery_id}"
                current = config.recovery_limit if ":manual-" in task else (
                    (config.requirements_output_limit if spec else None) or config.max_output_tokens
                )
                st.subheader("需求规格尚未生成" if spec else "失败恢复")
                st.caption(f"本轮 {len(batch)} 次请求，共等待 {elapsed:.0f} 秒 · {diagnostic}")
                if timeout_failure:
                    st.info("保留已确认的方案，从整理需求规格继续。超时请求的用量未知，可能已计费。")
                elif "截断" in diagnostic:
                    st.info("上次输出没有写完，建议提高单次上限并精简说明。")
                elif failed["status"] == "rejected":
                    st.warning("请先检查接口授权、模型名称和剩余额度。")
                elif failed["status"] == "unknown":
                    st.info("未收到完整结果，请检查网络和接口。上次请求可能已计费。")
                else:
                    st.info("输出未通过检查。可补充修复建议，需求冲突请返回人工确认。")
                options = sorted({current, 8192, 16384, 32768})
                default = 16384 if spec and "截断" in diagnostic and current < 16384 else current
                stream, timeout = False, 300
                with st.expander("高级设置 · 模型、输出与修复建议"):
                    if spec:
                        stream = st.checkbox("流式接收（接口需支持）",
                                             value=(failed["model"] or config.model).lower().startswith("qwen"),
                                             key=f"stream-{key}")
                        timeout = st.selectbox("请求超时（秒）", [120, 300, 450, 600], index=1, key=f"timeout-{key}")
                    limit = st.selectbox("单次输出上限（Token）", options, index=options.index(default),
                                         key=f"limit-{key}")
                    expand = spec and limit < 32768 and st.checkbox(
                        "截断后自动加倍，最高 32768 Token（可能增加费用）", key=f"expand-{key}")
                    model = st.text_input("仅本节点更换模型（同一接口）",
                                          value=config.recovery_model if ":manual-" in task else "",
                                          placeholder=failed["model"] or config.model, max_chars=100, key=f"model-{key}")
                    note = st.text_area("修复建议（选填）",
                                        value=config.recovery_note if ":manual-" in task else "",
                                        placeholder="例如，精简描述，保留全部需求编号和验收标准。", max_chars=1200,
                                        key=f"note-{key}")
                if spec:
                    st.write(f"{'流式接收' if stream else '普通接收'} · 超时 {timeout} 秒 · 输出上限 {limit} Token")
                    st.caption("请求超时后停止，不重复发送。格式错误或截断时本轮最多请求 3 次。成功后继续后续流程。")
                else:
                    st.caption("保留进度，最多 3 次请求，仍受预算与节点限制。")
                if st.button("从需求规格继续" if spec else "保存设置并重试当前节点", key=f"adjust-{key}", type="primary"):
                    try:
                        if redact_secrets(note) != note or redact_secrets(model) != model:
                            raise ValueError("请勿在此填写密钥。")
                        service.store.prepare_retry(run_id, run["revision"], run["config"], task,
                                                    limit, note, model, expand, stream=stream, timeout=timeout)
                        schedule(run_id)
                    except ValueError as exc:
                        st.error(zh(redact_secrets(str(exc))))
            if config.workflow_mode == "full":
                st.caption("返回会从最近可恢复的人工决策点创建副本，后续步骤需重新执行。")
                if st.button("返回上一次人工确认（另存任务）", key=f"back-{run_id}"):
                    try:
                        schedule(service.fork_last_decision(run_id, run["revision"]))
                    except (Busy, ValueError) as exc:
                        st.error(zh(str(exc)))
                with st.expander("修改原始需求，另建任务"):
                    st.caption("保留原任务和附件。新任务从头评审，会重新消耗额度。")
                    idea = st.text_area("修改需求", board.idea, height=240, max_chars=10000, key=f"edit-{run_id}")
                    if st.button("另存为新任务并开始", disabled=not idea.strip() or idea.strip() == board.idea.strip(),
                                 key=f"fork-{run_id}"):
                        try:
                            schedule(service.create(idea.strip(), config.without_recovery(), design_reference=board.design_reference))
                        except ValueError as exc:
                            st.error(zh(redact_secrets(str(exc))))
transcript = service.store.chat_messages(run_id)
thread = st.container(border=False, key=f"thread-{run_id}")
with thread:
    message("user", board.idea)
    if board.design_reference:
        with st.expander("原始设计规格附件", icon=":material/attach_file:"):
            st.text(board.design_reference.name)
            st.code(board.design_reference.text, wrap_lines=True)
    if board.decisions and (not transcript or board.project_build):
        with st.expander("此前的决定", icon=":material/history:"):
            for decision in board.decisions:
                st.write(f"{STAGES[decision.kind]} · {decision_text(decision)}")
    for entry in transcript:
        message(entry["kind"], entry["content"])

if active or run["status"] == "running":
    with thread:
        if pending_chat := st.session_state.get("pending_chat"):
            request_id, content = pending_chat
            if not any(
                entry["request_id"] == request_id
                and entry["kind"] == "user"
                and entry["content"] == content.strip()
                for entry in transcript
            ):
                message("user", content)
        with st.chat_message("开发助手", avatar=":material/terminal:"):
            running(run_id)
    st.stop()

if board.engineering is None and not config.technical_mode and st.button(
    "用原始想法生成技术报告", type="primary"
):
    try:
        schedule(service.create(board.idea, configured_model(), name=run["name"]))
    except ValueError as exc:
        st.error(zh(str(exc)))

plan_failed = bool(
    board.engineering and run["status"] == "failed"
    and run["stage"] in {"task_decompose", "plan_review", "plan_repair"}
)
if service.can_recheck_practical(run, board, config):
    st.info("可以按当前版本重新核对普通待验证条件，无需重新探索整个方案。")
    if st.button("核对当前方案并继续", key=f"practical-resume-{run_id}"):
        schedule(run_id)

if plan_failed:
    st.error(zh(run["error"] or "任务计划生成或评审失败。"))
    if not retry_panel and st.button("继续任务", key=f"resume-plan-{run_id}"):
        schedule(run_id)

if board.deliberation and board.deliberation.selected_tier:
    st.caption(f"论证档位 {board.deliberation.selected_tier} · {board.deliberation.tier_rationale}")
request = service.request(run_id) if config.mode != "mock" or config.uses_funnel else None
approval_slot = render_engineering(service, run_id, board, schedule_task, request=request)

if (f := funnel.state(board)) and f.scope_frozen:
    with st.expander("已冻结范围与变更申请"):
        st.write("首版功能　" + "、".join(f.required_features))
        st.caption("关联决策　" + "、".join(f.decision_refs))
        for repair in f.repairs:
            if repair.get("action") == "complete_flow_modules":
                changes = [f"{flow} 补入 {'、'.join(ids)}" for flow, ids in repair["added"].items()]
                st.caption("已按当前规格补齐流程模块引用　" + "；".join(changes))
        st.write("明确排除　" + ("、".join(f.excluded_features) or "无"))
        st.write("以后版本　" + ("、".join(f.deferred_features) or "无"))
        if (len(f.reopen_history) < config.max_reopens and not board.deliberation.pause
                and (run["status"] == "partial" or (request and request["kind"] in APPROVAL_QUESTIONS))):
            targets = {"required_features": "纳入首版", "deferred_features": "推迟", "excluded_features": "排除"}
            edits = {"rename": "改名", "split": "拆分", "merge": "合并", "delete": "删除"}
            targets.update(edits)
            alternatives = funnel.reopen_targets(board)
            if alternatives:
                targets["direction"] = "改选已评审的方向"
            target = st.selectbox("最小变更范围", list(targets), format_func=targets.get)
            with st.form(f"change-{run_id}-{run['revision']}"):
                extra = {}
                if target in edits:
                    sources = st.multiselect("来源功能", f.required_features)
                    labels = "" if target == "delete" else st.text_area("新功能名，每行一个")
                    extra = dict(sources=sources, names=[x.strip() for x in labels.splitlines() if x.strip()])
                    name = ""
                else:
                    name = (st.selectbox("改选方向", list(alternatives), format_func=alternatives.get)
                        if target == "direction" else st.text_input("单项功能名称", max_chars=120))
                cause = st.selectbox("变更原因", list(funnel.REOPEN_CAUSES), format_func=funnel.REOPEN_CAUSES.get)
                evidence = st.text_area("变更依据或用户新要求", max_chars=1200)
                if st.form_submit_button("提交变更申请"):
                    change = dict(revision=run["revision"], name=name, target=target, cause=cause, evidence=evidence, **extra)
                    try:
                        funnel.change_request(board, change, config.max_reopens)
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        st.session_state.active_task = st.session_state.next_task = run_id
                        st.session_state.pending_chat = None
                        st.session_state.work = pool.submit(service.execute, run_id, reopen=change)
                        st.rerun()

if request:
    if not any(
        row["kind"] == "question" and row["request_id"] == request["id"] for row in transcript
    ):
        with thread:
            message("assistant", question_text(request))
    if request["kind"] == "funnel_assumption":
        current = request["payload"]
        with st.form(f"assumption-{request['id']}"):
            st.subheader(f"核对假设 {current['step']} / {current['total']}")
            st.progress((current["step"] - 1) / current["total"])
            statement = st.text_area("当前假设，可直接修改", value=current["statement"],
                                     max_chars=max(1200, len(current["statement"])), key=f"text-{request['id']}")
            st.caption(current["hint"])
            if current["needs_evidence"]:
                source = st.text_input("依据来源", max_chars=1200, key=f"source-{request['id']}")
                excerpt = st.text_area("依据摘要", max_chars=1200, key=f"excerpt-{request['id']}")
            else:
                st.caption("确认的是需求表述。实际测试和授权仍需单独核实。")
            if st.form_submit_button("确认本条并继续", type="primary"):
                value = {"action": "confirm", "ref": current["ref"], "snapshot": current["snapshot"]}
                if statement.strip() != current["statement"]:
                    value.update(action="edit", statement=statement.strip())
                if current["needs_evidence"]:
                    value.update(source=source.strip(), excerpt=excerpt.strip())
                reason = "修改并确认本条假设" if value["action"] == "edit" else "确认本条假设"
                try:
                    validate_answer(request, {"request_id": request["id"], "value": value, "reason": reason})
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    schedule_approval(run_id, request, value, reason)
    if request["kind"] == "condition_attest":
        current = request["payload"]
        with st.form(f"attest-{request['id']}"):
            st.subheader("人工书面确认待验证条件")
            st.caption(
                "这些条件尚未验证。请逐条写明数据来源或授权的书面依据并签署确认人"
                "（老师、项目负责人或数据授权方）。提交后依据作为证据交独立复核，不跳过门禁。"
            )
            confirmor = st.text_input(
                "确认人", max_chars=120, key=f"confirmor-{request['id']}",
            )
            verdict_options = {"支持（书面依据表明条件成立）": "supported",
                               "反驳（书面依据表明不成立）": "refuted"}
            rows = []
            for ref, text in current["conditions"].items():
                st.markdown(f"**{ref}**　{zh(text)}")
                verdict = st.selectbox(
                    f"{ref} 的结论", list(verdict_options), key=f"verdict-{ref}-{request['id']}",
                )
                source = st.text_input(
                    f"{ref} 的书面依据来源", max_chars=2400, key=f"source-{ref}-{request['id']}",
                )
                excerpt = st.text_area(
                    f"{ref} 的依据摘要", max_chars=2400, key=f"excerpt-{ref}-{request['id']}",
                )
                rows.append({
                    "ref": ref, "verdict": verdict_options[verdict],
                    "source": source.strip(), "excerpt": excerpt.strip(),
                })
            if st.form_submit_button("提交书面确认并复核", type="primary"):
                value = {
                    "snapshot": current["snapshot"],
                    "confirmor": confirmor.strip(),
                    "conditions": rows,
                }
                reason = "逐条书面确认待验证条件的依据"
                try:
                    validate_answer(request, {
                        "request_id": request["id"], "value": value, "reason": reason,
                    })
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    schedule_approval(run_id, request, value, reason)
    if request["kind"] == "funnel_reopen":
        for label in ("批准", "拒绝"):
            if st.button(label, key=f"{request['id']}-{label}"):
                schedule(run_id, (request["id"], label))
    if request["kind"] in APPROVAL_QUESTIONS:
        proposal_question = request["kind"] == "proposal_confirm"
        if proposal_question:
            option = next(item for item in board.options if item.id == board.proposal.option_id)
            st.subheader("推荐建设方案")
            render_section_header(
                "deliberate",
                option.title,
                "综合评分、约束筛查与多角色复核后推荐的首选建设方向",
                badge="推荐建设方案",
                tone="teal",
            )
            if deferred := request["payload"].get("deferred_confirmations"):
                with st.expander(
                    f"智能体替你做的默认假设（{len(deferred)} 项，请确认或修改）",
                    icon=":material/auto_fix_high:",
                ):
                    for item in deferred:
                        label = "范围" if item.get("kind") == "scope" else "风险"
                        st.markdown(f"- **{label}**：{item.get('question', '')}")
                        st.caption(f"默认采用：{item.get('default', '')}")
            if board.proposal_review_issues:
                st.warning("这份推荐方案还有待处理的评审条件。")
                for issue in board.proposal_review_issues:
                    st.write(zh(issue))
            for title, content in board.proposal.sections.items():
                with st.expander(title, expanded=title in {
                    "产品目标", "核心场景", "范围与非目标", "核心功能", "验收标准", "实施前待验证条件",
                }):
                    st.markdown(zh(content))
            if board.signoffs:
                signoff_tone = {
                    "approve": "success",
                    "accept_with_reservation": "teal",
                    "conditional": "warning",
                    "dissent": "warning",
                    "block": "danger",
                    "reject": "danger",
                }
                render_status_pills([
                    (ROLE_NAMES[role], SIGNOFF[signoff.verdict],
                     signoff_tone.get(signoff.verdict, "default"))
                    for role, signoff in board.signoffs.items()
                ])
            with st.expander("各角色的复核结论", icon=":material/verified_user:"):
                for role, signoff in board.signoffs.items():
                    st.write(f"{ROLE_NAMES[role]} · {SIGNOFF[signoff.verdict]} · {zh(signoff.reason)}")
            if evidence_targets := request["payload"].get("evidence_targets"):
                with st.expander("补充事实核查材料"), st.form(f"evidence-{request['id']}"):
                    issue_ids = st.multiselect(
                        "此材料核查的异议", list(evidence_targets), default=list(evidence_targets)[:1],
                        format_func=lambda ref: f"{ref} · {evidence_targets[ref]}",
                    )
                    verdicts = {"材料支持": "supported", "材料反驳": "refuted", "材料不足": "inconclusive"}
                    verdict = st.selectbox("核查结论", list(verdicts))
                    source = st.text_input("可核对的材料来源", max_chars=2400)
                    excerpt = st.text_area("材料摘要", max_chars=2400)
                    if st.form_submit_button("提交材料并复核"):
                        if not (issue_ids and source.strip() and excerpt.strip()):
                            st.error("请选择关联异议并填写材料来源和摘要。")
                        else:
                            schedule_approval(run_id, request, {
                                "action": "provide_evidence", "snapshot": request["payload"]["snapshot"],
                                "issue_ids": issue_ids, "verdict": verdicts[verdict],
                                "source": source, "excerpt": excerpt,
                            }, "补充所选事实异议的核查材料")
        if count := request["payload"].get("review_count"):
            label = "重新核对假设" if (
                request["kind"] == "requirements_confirm" and any(
                    d.kind == "funnel_assumption" and d.value["ref"].startswith("SPEC-")
                    for d in board.decisions
                )
            ) else "逐条核对待验证假设"
            if st.button(f"{label}（{count} 项）", key=f"verify-{request['id']}"):
                schedule_approval(run_id, request, {
                    "action": "review_assumptions", "snapshot": request["payload"]["snapshot"],
                }, "逐条核对待验证假设")
        confirmation_labels = {
            "requirements_confirm": "确认需求规格并继续" if funnel.state(board) else "确认当前版本并继续",
            "proposal_confirm": "确认产品方向",
            "design_confirm": "确认设计规格并完成作业一" if config.stop_after_design else "确认设计规格并拆任务",
            "plan_confirm": (
                "复核并确认任务计划" if request["payload"].get("review_required") else "确认任务计划"
            ),
        }
        if request["kind"] == "requirements_confirm" and (
            (request["payload"]["document"].get("decision_context") or {}).get("execution_status") == "conditional"
        ):
            confirmation_labels["requirements_confirm"] = "确认规格并保留待验证条件"
        with (approval_slot or st.container()), st.form(f"approval-{request['id']}"):
            can_recheck = request["kind"] == "plan_confirm" and request["payload"].get("approval_blocked")
            can_repair = can_recheck and request["payload"].get("repair_available", True)
            if can_repair:
                st.caption("可以直接让 Agent 根据评审意见修复，修改意见留空即可。")
            elif can_recheck:
                st.caption("如需补充，请描述你希望用户怎样使用。Agent 会根据新说明尝试修复。")
            feedback = st.text_area(
                "使用需求或补充说明（选填）" if can_recheck else "修改意见，退回时必填",
                max_chars=2400,
            )
            feedback_options = request["payload"].get("feedback_options", {})
            feedback_scope = "auto"
            feedback_option = None
            if feedback_options:
                scopes = {
                    "auto": "按修改意见判断", "wording": "只改文档措辞",
                    "candidate": "修改候选功能", "technical": "修改候选技术细节",
                    "goal": "改变核心目标", "scope": "改变范围或约束",
                }
                feedback_scope = st.selectbox("退回修改的范围", list(scopes), format_func=scopes.get)
                if len(feedback_options) > 1 and feedback_scope in {"candidate", "technical"}:
                    selected_ref = board.proposal.option_id
                    options = [selected_ref, *(ref for ref in feedback_options if ref != selected_ref)]
                    feedback_option = st.selectbox(
                        "候选（用于功能或技术细节修改）", options,
                        format_func=lambda ref: f"{ref} · {feedback_options[ref]}",
                    )
            risk_ack = st.checkbox("我已查看遗留问题与风险") if (
                request["payload"].get("needs_risk_ack")
            ) else False
            actions = st.columns(4 if can_repair else 3 if can_recheck else 2)
            confirm, reject = actions[:2]
            approved = confirm.form_submit_button(
                confirmation_labels.get(request["kind"], "确认当前版本并继续"),
                type="primary",
                icon=":material/check_circle:",
                disabled=bool(request["payload"].get("approval_blocked")),
            )
            rejected = reject.form_submit_button(
                "调整方向或补充需求" if proposal_question else
                ("补充说明并修复" if can_recheck else "退回修改"),
                icon=":material/edit_note:",
                disabled=bool(proposal_question and request["payload"].get("scope_frozen")),
            )
            rechecked = can_recheck and actions[2].form_submit_button(
                "复核当前计划",
                icon=":material/fact_check:",
            )
            repair_requested = can_repair and actions[3].form_submit_button(
                "让 Agent 自动修复",
                icon=":material/auto_fix_high:",
            )
        if repair_requested or (rejected and can_recheck and feedback.strip()):
            schedule_approval(run_id, request, {
                "action": "repair_plan", "snapshot": request["payload"]["snapshot"],
                "feedback": feedback.strip(),
            }, feedback.strip() or "根据评审意见检查需求、设计和任务，并修复技术矛盾")
        elif rechecked:
            schedule_approval(run_id, request, {
                "action": "recheck_plan", "snapshot": request["payload"]["snapshot"],
            }, feedback.strip() or "对照已确认规格、任务原文和依赖重新核对评审意见")
        elif approved or rejected:
            if rejected and not feedback.strip():
                st.error("请补充你期望的使用方式。" if can_recheck else "请填写修改意见。")
            elif approved and request["payload"].get("needs_risk_ack") and not risk_ack:
                st.error("请先查看并确认遗留风险。")
            else:
                value = {
                    "approve": approved, "snapshot": request["payload"]["snapshot"],
                    "feedback": feedback, "risk_ack": risk_ack,
                }
                if rejected and feedback_options:
                    value["feedback_scope"] = feedback_scope
                    if feedback_option and feedback_scope in {"candidate", "technical"}:
                        value["option_id"] = feedback_option
                schedule_approval(run_id, request, value, feedback.strip() or "已审阅并确认当前版本")
        activity_panel(run)
        if board.options or board.deliberation:
            details(run_id, board, config, service.store.call_log(run_id))
        st.stop()
    if request["kind"] in {"funnel_directions", "funnel_tradeoff"} or (
        request["kind"] == "select" and request["payload"].get("round") == 2
    ):
        kind, payload = request["kind"], request["payload"]
        with st.form(f"funnel-{request['id']}"):
            if kind == "funnel_directions":
                names = {x["id"]: x["title"] for x in payload["options"]}
                picks = st.multiselect("保留的方向", list(names), default=payload["recommended_ids"],
                                       format_func=names.get, max_selections=3)
                excluded = st.multiselect("明确排除的方向", list(names), format_func=names.get)
                value = {"option_ids": picks, "excluded_ids": excluded}
            elif kind == "select":
                names = {x["option_id"]: x["title"] for x in payload["rankings"]}
                value = {"option_id": st.radio("唯一方向", list(names), format_func=names.get,
                                               index=list(names).index(payload["recommended_id"]))}
            else:
                value = {"choice": "accept", "choices": {}}
                for item in payload["tradeoffs"]:
                    labels = {x["id"]: x["label"] for x in item["options"]}
                    value["choices"][item["decision_id"]] = st.radio(
                        item["title"], list(labels), format_func=labels.get,
                        index=list(labels).index(item["recommended_option"]),
                        key=f"{request['id']}-{item['decision_id']}",
                    )
            for label, key in [("排除", "excluded_features"), ("增加", "required_features"),
                               ("延期", "deferred_features")]:
                if kind == "funnel_tradeoff" or (kind == "funnel_directions" and label == "排除"):
                    raw = st.text_input(f"{label}功能（用顿号分隔）")
                    value[key] = [x.strip() for x in re.split("[、,，]", raw) if x.strip()]
            note = st.text_area("补充产品偏好或意见", max_chars=2400)
            if note:
                value["custom_decision" if kind == "funnel_tradeoff" else "preferences"] = note
            submitted = st.form_submit_button("确认选择", type="primary")
            adopt_all = st.form_submit_button("采纳全部推荐")
        if adopt_all:
            if kind == "funnel_tradeoff":
                value["choices"] = {}
            elif kind == "select":
                value["option_id"] = payload["recommended_id"]
            else:
                value["option_ids"] = payload["recommended_ids"]
        if submitted or adopt_all:
            from integration.human import validate_answer

            reason = note.strip() or "确认当前产品选择"
            try:
                validate_answer(request, {"request_id": request["id"], "value": value, "reason": reason})
            except ValueError as exc:
                st.error(str(exc))
            else:
                schedule_approval(run_id, request, value, reason)
    if request["kind"] in DEVELOPMENT_QUESTIONS:
        questions = request["payload"]["questions"]
        with thread:
            if len(questions) == 1:
                opts = questions[0].get("options", [])
                if len(opts) >= 2:
                    cols = st.columns(2)
                    for index, option in enumerate(opts, 1):
                        if cols[(index - 1) % 2].button(
                            option,
                            key=f"choice-{request['id']}-{index}",
                            icon=":material/arrow_forward:",
                            width="stretch",
                        ):
                            schedule(run_id, (request["id"], f"选 {index}"))
                else:
                    for index, option in enumerate(opts, 1):
                        if st.button(
                            option,
                            key=f"choice-{request['id']}-{index}",
                            icon=":material/arrow_forward:",
                        ):
                            schedule(run_id, (request["id"], f"选 {index}"))
            label = "采用建议范围并继续" if request["payload"].get("problem_clarification") else "你决定"
            if st.button(
                label,
                key=f"delegate-{request['id']}",
                icon=":material/auto_awesome:",
            ):
                schedule(run_id, (request["id"], "你决定"))
    placeholder = (
        "填写首版目标和范围"
        if request["payload"].get("problem_clarification") else "回复上面的问题"
    )
    if reply := st.chat_input(placeholder, key=f"reply-{run_id}", max_chars=2400):
        schedule(run_id, (request["id"], reply))
    if board.project_build:
        if st.button("停止构建", key=f"cancel-waiting-build-{run_id}"):
            service.store.request_cancel(run_id)
            st.rerun()
    else:
        activity_panel(run)
    if board.options or board.deliberation:
        details(run_id, board, config, service.store.call_log(run_id))
    st.stop()

if config.mode != "mock" and (pause := service.resumable_pause(run, board, config)):
    with thread:
        st.info(f"{board.stop_reason}进度和已用量已保存。")
        if pause.kind == "graph_steps":
            if st.button("从检查点继续", key=f"resume-graph-{run_id}"):
                schedule_budget_resume(run_id, run["revision"])
        elif config.auto_expand_budget is True:
            st.caption("请求次数、Token 和运行时间额度会自动调整。协商轮次和停滞检查仍然生效。")
            if pause.kind in {"calls", "tokens", "seconds"} and st.button(
                "从保存的进度继续", key=f"auto-resume-{run_id}",
            ):
                schedule(run_id)
        else:
            limit, maximum = service.resume_bounds(pause, config)
            if pause.kind == "tokens" and run["stage"] in {"plan_review", "plan_repair"}:
                if st.button("按原预算重新核对计划", key=f"retry-plan-budget-{run_id}"):
                    schedule_budget_resume(run_id, run["revision"])
            if pause.kind == "tokens" and pause.phase:
                used = service.store.stage_token_usage(run_id, pause.phase)
                st.caption(f"{PHASE_LABELS[pause.phase]}阶段已占用 {used:,} / {limit:,} Token。")
                if run["stage"] == "review_revision" and st.button("按当前预算继续复核", key=f"retry-budget-{run_id}"):
                    schedule_budget_resume(run_id, run["revision"])
            if maximum is None or limit < maximum:
                labels = {"tokens": "Token", "calls": "请求次数", "seconds": "运行秒数", "rounds": "协商轮次"}
                scope = PHASE_LABELS[pause.phase] if pause.phase else "构建" if pause.build else "任务"
                suggested = limit + (50_000 if pause.kind == "tokens" else 1)
                if maximum is not None:
                    suggested = min(suggested, maximum)
                with st.form(f"resume-limit-{run_id}-{run['revision']}"):
                    new_limit = st.number_input(
                        f"新的{scope}{labels[pause.kind]}上限", min_value=limit + 1,
                        max_value=maximum, value=suggested, step=1,
                    )
                    st.caption("已累计的用量和轮次继续计入对应的上限。")
                    if pause.kind == "tokens" and config.token_price_per_million:
                        st.caption(f"调整后估算费用上限为 {new_limit * config.token_price_per_million / 1e6:.4f} 元。")
                    if st.form_submit_button("更新上限并继续", type="primary"):
                        schedule_budget_resume(run_id, run["revision"], int(new_limit))
elif service.can_recover_plan(run, board):
    with thread:
        st.info("任务拆分未通过范围校验，已保留确认过的设计。")
        if st.button("从已确认设计恢复任务拆分", key=f"recover-plan-{run_id}", type="primary"):
            schedule(run_id)
elif service.can_recover_requirements(run, board):
    with thread:
        st.info("已保存首版范围和需求草稿。可以重新校验原稿，再逐条核对假设。")
        if st.button("复查草稿并核对假设", key=f"recover-spec-{run_id}", type="primary"):
            schedule(run_id)
elif ((config.mode != "mock" or config.uses_funnel) and (can_reopen_conditional := getattr(service, "can_reopen_conditional", None))
      and can_reopen_conditional(run, board)):
    with thread:
        st.info("产品方向和规格已保存。以下条件待验证，实施暂缓。")
        conditions = board.engineering.requirements.decision_context.verification_conditions
        linked_assumptions = {
            item.assumption_id for item in board.objections if item.id in conditions and item.kind == "factual"
        }
        for ref, condition in conditions.items():
            if ref not in linked_assumptions:
                st.write(zh(f"{ref} · {condition}"))
        if st.button("补充条件或调整方案", key=f"reopen-conditional-{run_id}", type="primary"):
            schedule(run_id)
elif service.can_reopen_problem(run, board):
    with thread:
        st.info("任务已保留当前进度。确认首版范围后可以从这里继续。")
        if st.button("补充首版范围并继续", key=f"reopen-problem-{run_id}", type="primary"):
            schedule(run_id)
elif (config.mode != "mock" and (can_recheck_coverage := getattr(service, "can_recheck_coverage", None))
      and can_recheck_coverage(run, board)):
    with thread:
        st.info("已有候选覆盖核心目标并具备验证路径，可以继续评审。")
        if st.button("从已保存的候选继续", key=f"recheck-coverage-{run_id}", type="primary"):
            schedule(run_id)
elif config.mode != "mock" and service.can_review_reserve(run, board):
    with thread:
        st.info("已审候选仍有阻断事项，可以评审其他备选方案。")
        if st.button("继续评审备选方案", key=f"review-reserve-{run_id}", type="primary"):
            schedule(run_id)
elif config.mode != "mock" and service.can_reopen_signoff(run, board):
    with thread:
        st.info("方案已保存，可以提交事实证据或退回调整。")
        if st.button("补充签署证据", key=f"reopen-signoff-{run_id}", type="primary"):
            schedule(run_id)
elif not retry_panel and not plan_failed and (board.stop_reason or run["error"]):
    with thread:
        message("assistant", zh(run["error"] or board.stop_reason))
if (
    not retry_panel and not plan_failed and config.mode != "mock"
    and run["status"] in {"queued", "interrupted", "failed"}
    and st.button("继续构建" if board.project_build else "继续任务")
):
    schedule(run_id)

calls = service.store.call_log(run_id)
if not board.project_build:
    activity_panel(run)
if build := board.project_build:
    result = board.project_result
    badge_text = "构建记录"
    badge_tone = "accent"
    acceptance_val = "未运行"
    acceptance_tone = "default"
    if result and result.acceptance:
        badge_map = {"passed": "验收通过", "failed": "验收失败", "not_run": "验收未运行"}
        tone_map = {"passed": "success", "failed": "danger", "not_run": "warning"}
        acceptance_val = badge_map[result.acceptance.status]
        acceptance_tone = tone_map[result.acceptance.status]
        badge_text = acceptance_val
        badge_tone = acceptance_tone
    render_section_header(
        "build",
        "项目构建产物",
        f"来源「{build.source_name}」· 第 {build.source_revision} 版",
        badge=badge_text,
        tone=badge_tone,
    )
    if result:
        render_metric_strip([
            ("输出文件", str(len(result.files)), "accent"),
            ("本机验收", acceptance_val, acceptance_tone),
            ("审查提示", str(len(result.review_notes)), "warning" if result.review_notes else "success"),
        ])
    st.code(build.directory, language=None)
    if result:
        files_tab, checks_tab = st.tabs(["项目文件", "验收结果"])
        with checks_tab:
            st.caption("打开项目里的 README.md，按说明配置、启动和运行测试。")
            if check := result.acceptance:
                badge = {"passed": "验收通过", "failed": "验收失败", "not_run": "验收未运行"}
                st.write(f"**{badge[check.status]}** · {check.summary}")
                if check.output:
                    with st.expander("运行验收日志"):
                        st.code(check.output, language=None)
            if result.review_notes:
                st.warning("源码审查仍有待处理事项，请在验收前查看。")
                for note in result.review_notes:
                    st.text(note)
        with files_tab:
            name = st.selectbox(
                "项目文件",
                sorted(result.files),
                key=f"build-file-{run_id}",
                index=sorted(result.files).index("README.md") if "README.md" in result.files else 0,
            )
            if name:
                folder = Path(build.directory).resolve()
                path = folder / name
                try:
                    if path.resolve(strict=True) != path or path.stat().st_size > 360_000:
                        raise ValueError
                    content = path.read_bytes()
                    if hashlib.sha256(content).hexdigest() != result.files[name]:
                        raise ValueError
                except (OSError, ValueError, RuntimeError):
                    st.caption("文件已移动或修改，可在目标目录查看当前版本。")
                else:
                    syntax = {
                        ".py": "python",
                        ".js": "javascript",
                        ".json": "json",
                        ".html": "html",
                        ".css": "css",
                        ".md": "markdown",
                        ".sql": "sql",
                    }
                    st.code(content.decode("utf-8"), language=syntax.get(path.suffix))
                    st.download_button(
                        "下载此文件",
                        content,
                        file_name=path.name,
                        mime="text/plain",
                        icon=":material/download:",
                    )
elif board.technical_report and board.engineering is None:
    with thread, st.chat_message("开发助手", avatar=":material/terminal:"):
        st.subheader("软件开发技术报告")
        title = "目标、角色与版本范围"
        st.write(technical_body(title, board.technical_report.sections.get(title, "")))
    with st.expander("查看完整技术报告"):
        for title, content in board.technical_report.sections.items():
            st.markdown(f"### {title}\n\n{technical_body(title, content)}")
    if board.engineering is None and st.button("按当前报告生成任务编排", type="primary"):
        try:
            schedule(service.create_planning(run_id, run["revision"]))
        except (ValueError, Busy) as exc:
            st.error(str(exc))
elif board.proposal:
    with thread, st.chat_message("开发助手", avatar=":material/terminal:"):
        st.subheader("论证方案")
        option = next(item for item in board.options if item.id == board.proposal.option_id)
        st.write(zh(option.title))
        summary = {"目标用户", "价值主张", "核心功能"}
        for title, content in board.proposal.sections.items():
            if title in summary:
                st.markdown(f"**{zh(title)}**\n\n{zh(content)}")
        with st.expander("完整方案"):
            for title, content in board.proposal.sections.items():
                st.markdown(f"**{zh(title)}**\n\n{zh(content)}")
        if board.signoffs:
            with st.expander("专家签署"):
                for role, signoff in board.signoffs.items():
                    st.write(
                        f"{ROLE_NAMES[role]} · {SIGNOFF[signoff.verdict]} · {zh(signoff.reason)}"
                    )

if service.can_build(run, board):
    with st.expander("确认方案并构建项目", icon=":material/rocket_launch:"):
        if run["status"] == "partial":
            st.warning("这版报告标为待复核草案。请先查看其中的待处理事项。")
        estimate = None
        try:
            build_config = configured_model()
            build_limits = budget_inputs(f"build-{run_id}")
            if build_config.mode != "mock":
                estimate = service.estimate_stage_cost(run_id, "build", config=build_config)
                show_cost(estimate)
        except ValueError as exc:
            st.warning(zh(str(exc)))
            build_config = None
        with st.form(f"build-{run_id}"):
            st.caption("工作台将在指定目录生成源码、测试和启动说明。目录不存在时会自动创建。")
            directory = st.text_input("项目目录", placeholder="~/Downloads/我的软件项目")
            if os.getenv("SE_AGENTS_SEGMENTED_REVIEW") == "1":
                st.caption("依次检查代码、测试文件和说明文档。每批未通过会先修复。勾选下项后才会实际运行程序。")
            verify = st.checkbox(
                "运行本机验收",
                help="Python 项目复用工作台的 Python。会在临时目录执行生成的代码。"
                "只在信任生成内容时启用，本机运行仍可能访问网络和本机文件。",
            )
            approved = st.checkbox("我已审阅并确认这版技术方案")
            cost_ok = not estimate or st.checkbox(
                "确认上述模型用量和费用设置", key=f"usage-{run_id}-{run['revision']}-{build_config.model}",
            )
            if st.form_submit_button(
                "开始构建项目",
                type="primary",
                icon=":material/rocket_launch:",
            ):
                if not cost_ok or build_config is None:
                    st.error("请先配置模型并确认用量。")
                elif not approved:
                    st.error("请先确认这版技术方案。")
                else:
                    try:
                        build_id = service.create_build(
                            run_id, run["revision"], directory, verify_locally=verify,
                            build_max_tokens=build_limits["max_tokens"],
                            token_price_per_million=build_limits["token_price_per_million"],
                        )
                    except (ValueError, OSError) as exc:
                        st.error(zh(str(exc)))
                    else:
                        schedule(build_id)

if not board.project_build and (
    board.technical_report or board.proposal or board.options or board.outcome
):
    filename = re.sub(r'[\\/:*?"<>|]+', "－", run["name"])
    report, data = st.columns(2)
    report_title = (
        "任务编排" if board.engineering and board.engineering.plan
        else "技术报告" if board.technical_report
        else "设计规格" if board.engineering and board.engineering.design else "论证摘要"
    )
    report.download_button(
        f"下载{report_title}",
        export_markdown(board, config, run, calls),
        file_name=f"{filename}－{report_title}.md",
        mime="text/markdown",
        type="primary",
        icon=":material/download:",
        width="stretch",
    )
    data.download_button(
        "导出数据",
        export_json(board, config, run, calls),
        file_name=f"{filename}－分析数据.json",
        mime="application/json",
        icon=":material/data_object:",
        width="stretch",
    )
if not board.project_build and (
    board.options or board.deliberation or (board.engineering is None and (board.decisions or board.technical_report))
):
    details(run_id, board, config, calls)

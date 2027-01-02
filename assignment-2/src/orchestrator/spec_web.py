"""Browser entry point for importing and reviewing a product specification."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

from orchestrator.agent import ModelRequestError
from orchestrator.contracts import ContractError, content_hash, parse_design_spec
from orchestrator.plan import PlanError, compare_plans, validate_plan
from orchestrator.quality import metrics, quality_decompose

st.set_page_config(page_title="Part-2 · 任务编排", layout="wide")
st.title("Part-2 · 从产品规格到任务计划")
st.caption("分解 Agent → 审核 Agent ↔ 修订 Agent → 人工批准 → 执行 Agent 与任务验收")
sample = Path(os.environ.get("HOMEWORK2_SAMPLE_SPEC") or
              Path(__file__).resolve().parents[2] / "specs" / "arithmetic-design.json")
source = st.radio("输入来源", ["四则运算示例", "上传自己的 JSON"], horizontal=True)
if source == "四则运算示例":
    try:
        raw = sample.read_bytes()
    except OSError as exc:
        st.error(f"无法读取示例规格：{exc}")
        st.stop()
    st.download_button("下载示例规格 JSON", raw, sample.name, mime="application/json")
else:
    uploaded = st.file_uploader("上传产品规格 JSON", type=["json"])
    if uploaded is None:
        st.stop()
    raw = uploaded.getvalue()

try:
    spec = parse_design_spec(raw)
except ContractError as exc:
    st.error(str(exc))
    st.stop()

st.subheader(spec["spec"]["title"])
if overview := spec.get("extensions", {}).get("overview"):
    st.write(overview)
st.dataframe([{"编号": r["id"], "优先级": r["priority"],
               "需求": r["description"], "验收条件": r["acceptance"]}
              for r in spec["requirements"]], hide_index=True)
with st.expander("查看完整规格"):
    st.json(spec)

signature = spec["spec"]["content_hash"]
specification = json.dumps(spec, ensure_ascii=False, indent=2)
rounds = st.slider("最多自动修订次数", 0, 3, 1)
st.caption("点击后将规格发送给已配置的模型。每轮会显示审核结果，可能需要等待数分钟。")
if st.button("生成并审核任务计划", type="primary"):
    st.session_state.pop("review_result", None)
    with st.spinner("LangGraph 正在调度分解与审核…"):
        try:
            result = quality_decompose(specification, max_revisions=rounds)
            st.session_state["review_result"] = (signature, result)
        except (ContractError, ModelRequestError, PlanError, OSError) as exc:
            st.error(str(exc))

archive = sample.with_name("arithmetic-review-bundle.json")
if source == "四则运算示例" and archive.is_file():
    if st.button("载入已有的 86→88 分审核记录"):
        try:
            bundle = json.loads(archive.read_text(encoding="utf-8-sig"))
            validate_plan(bundle["plan"])
            original = parse_design_spec(bundle["plan"]["specification"])
            if original != spec:
                raise PlanError("审核记录对应的规格与当前规格不一致")
            st.session_state["review_result"] = (signature, bundle)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            st.error(f"无法载入审核记录：{exc}")

saved = st.session_state.get("review_result")
if saved and saved[0] == signature:
    result = saved[1]
    if result["status"] == "needs_manual" and len(result["history"]) < 4:
        if st.button("沿用审核意见，再修订一轮"):
            with st.spinner("正在修订候选计划并重新评分…"):
                try:
                    revised = quality_decompose(
                        specification, max_revisions=1, previous=result
                    )
                    st.session_state["review_result"] = (signature, revised)
                    st.rerun()
                except (ContractError, ModelRequestError, PlanError, OSError) as exc:
                    st.error(str(exc))
    st.subheader("任务计划")
    st.dataframe([
        {"任务": task["id"], "内容": task["name"],
         "依赖": "、".join(task["depends_on"]), "产物": "、".join(task["outputs"])}
        for task in result["plan"]["tasks"]
    ], hide_index=True)
    for item in result["history"]:
        with st.expander(f"第 {item['round'] + 1} 轮审核 · {item['review']['score']} 分"):
            st.json({"审核": item["review"], "覆盖检查": item["metrics"]})
    st.download_button("下载计划与审核记录", json.dumps(result, ensure_ascii=False, indent=2),
                       "review-bundle.json", mime="application/json")
    plan = result["plan"]
    validate_plan(plan)
    coverage = metrics(plan)
    missing = sorted(set(coverage["missing_implementation"]) |
                     set(coverage["missing_verification"]))
    try:
        same_spec = parse_design_spec(plan.get("specification", "")) == spec
    except ContractError:
        same_spec = False
    requirement_ids = {r["id"] for r in spec["requirements"]}
    valid = same_spec and set(plan["requirement_ids"]) == requirement_ids and not missing
    if not same_spec:
        st.error("候选计划与当前规格版本不一致，请按当前规格重新生成。")
    elif not valid:
        st.error("需求编号或实现、验证覆盖不符合规格。请退回修订。")
    elif result["status"] == "needs_manual":
        st.warning("模型评分未达阈值。请核对审核意见，填写理由后决定是否批准。")

    st.subheader("变更预览")
    baseline_upload = st.file_uploader("选择上一版已批准任务计划（首次审批可留空）", type=["json"])
    preview_valid = True
    preview_hash = None
    plan_hash = content_hash(plan)
    if baseline_upload is not None:
        try:
            baseline = json.loads(baseline_upload.getvalue().decode("utf-8-sig"))
            validate_plan(baseline)
            baseline_spec = parse_design_spec(baseline["specification"])
            previous_scope = {key: value for key, value in baseline_spec.items()
                              if key not in {"spec", "requirements"}}
            current_scope = {key: value for key, value in spec.items()
                             if key not in {"spec", "requirements"}}
            old_requirements = {item["id"]: item for item in baseline_spec["requirements"]}
            new_requirements = {item["id"]: item for item in spec["requirements"]}
            changed_requirements = {
                key for key in old_requirements.keys() | new_requirements.keys()
                if old_requirements.get(key) != new_requirements.get(key)
            }
            impact = compare_plans(
                baseline, plan, changed_requirements=changed_requirements,
                scope_changed=previous_scope != current_scope,
            )
            preview_hash = content_hash({"baseline": baseline, "impact": impact})
            labels = {
                "added": "新增任务", "removed": "移除任务", "changed": "直接修改",
                "requirement_impacted": "受规格变更影响", "downstream": "下游待复验",
                "reuse_candidates": "复用候选",
            }
            st.dataframe([
                {"变更": label, "任务": "、".join(impact[key]) or "无"}
                for key, label in labels.items()
            ], hide_index=True)
            if changed_requirements:
                st.write("变更需求 " + "、".join(sorted(changed_requirements)))
            st.caption("复用候选仍需核对原产物与证据，旧签收不会转入新版。")
        except (KeyError, TypeError, ValueError) as exc:
            preview_valid = False
            st.error(f"无法对照旧计划：{exc}")
    st.caption(f"规格版本 {signature} · 计划版本 {plan_hash}")
    reviewed = st.checkbox(
        "我已核对本版计划、需求覆盖和变更影响",
        key=content_hash({"spec": signature, "plan": plan_hash, "preview": preview_hash}),
        disabled=not preview_valid,
    )
    st.subheader("人工批准")
    decision_key = content_hash({"spec": signature, "plan": plan_hash, "preview": preview_hash})
    db_path = Path(os.environ.get("SE_AGENTS_DATA_DIR", "data")) / "homework2-plan-approvals.sqlite3"

    def approval_record(value=None, *, key=decision_key):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            if value is not None:
                db.execute("INSERT OR REPLACE INTO approvals VALUES (?, ?)",
                           (key, json.dumps(value, ensure_ascii=False)))
            row = db.execute("SELECT payload FROM approvals WHERE id = ?", (key,)).fetchone()
            return json.loads(row[0]) if row else None

    decision = approval_record()
    if decision is None and baseline_upload is None and valid:
        legacy_key = "decision-" + hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
        legacy = approval_record(key=legacy_key)
        if legacy:
            decision = approval_record({
                **legacy, "spec_hash": signature, "plan_hash": plan_hash, "preview_hash": None,
            })
    exported = archive.with_name("arithmetic-approved-plan.json")
    if decision is None and baseline_upload is None and exported.is_file() and valid:
        approved_plan = json.loads(exported.read_text(encoding="utf-8-sig"))
        reviewer = approved_plan.pop("confirmed_by", "")
        if reviewer and approved_plan == plan:
            decision = approval_record({
                "decision": "approved", "reviewer": reviewer, "source": "approved_plan_export",
                "reason": None, "recorded_at": None,
            })

    with st.form("plan-approval"):
        reviewer = st.text_input("审核人")
        reason = st.text_area("批准或退回理由")
        approve = st.form_submit_button("批准任务计划", disabled=not (valid and preview_valid and reviewed))
        reject = st.form_submit_button("退回修改")
    if approve or reject:
        if approve and not (valid and preview_valid and reviewed):
            st.error("请先核对本版预览和需求覆盖。")
        elif not reviewer.strip() or not reason.strip():
            st.error("请填写审核人和决定理由。")
        else:
            decision = approval_record({
                "decision": "approved" if approve else "returned",
                "reviewer": reviewer.strip(), "reason": reason.strip(),
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "spec_hash": signature, "plan_hash": plan_hash, "preview_hash": preview_hash,
            })
    if decision:
        if decision["decision"] == "approved" and valid and preview_valid:
            st.success(f"已批准 · 审核人：{decision['reviewer']}")
            if decision.get("source") == "approved_plan_export":
                st.caption("已从下载的计划恢复批准人。该计划文件没有保存原批准理由或时间。")
            if exported.is_file():
                ready_plan = json.loads(exported.read_text(encoding="utf-8-sig"))
                if ready_plan == {**plan, "confirmed_by": decision["reviewer"]}:
                    dashboard_url = os.environ.get("SE_AGENT_DASHBOARD_URL", "http://127.0.0.1:8515/")
                    st.link_button("打开已接入的执行看板", dashboard_url)
            st.download_button("下载已批准任务计划 JSON",
                               json.dumps({**plan, "confirmed_by": decision["reviewer"]},
                                          ensure_ascii=False, indent=2),
                               "development-plan.json", mime="application/json")
        else:
            st.warning("已记录退回。可根据审核意见修改规格并重新生成。")
        st.download_button("下载人工审批记录",
                           json.dumps({**result, "human_decision": decision},
                                      ensure_ascii=False, indent=2),
                           "approval-record.json", mime="application/json")

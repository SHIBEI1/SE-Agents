from __future__ import annotations

import re

from integration.schemas import Decision

STATUS = {
    "queued": "待开始",
    "running": "论证中",
    "waiting_input": "等你决定",
    "completed": "可供审阅",
    "partial": "部分结果",
    "failed": "执行失败",
    "cancelled": "已停止",
    "interrupted": "已中断",
}
STAGES = {
    "benchmark_direct_spec": "单角色生成对照规格",
    "problem_explore": "独立探索问题空间",
    "problem_definition": "汇总问题定义和探索矩阵",
    "problem_gate": "核对问题目标和范围",
    "semantic_cluster": "识别候选语义关系",
    "divergence_gate": "检查候选覆盖率",
    "supplement_divergence": "定向补充候选",
    "scope_refine": "细化单一方案",
    "funnel_directions": "筛选产品方向",
    "funnel_tradeoff": "确认首版范围",
    "funnel_assumption": "逐条核对待验证假设",
    "recover_requirements": "复查已保存的需求规格",
    "funnel_reopen": "复核范围变更",
    "condition_attest": "人工书面确认待验证条件",
    "condition_attestation": "人工书面确认待验证条件",
    "score_feedback": "复核有分歧的评分",
    "feedback_impact": "判断退回意见涉及的范围",
    "revise_feedback_option": "定向调整候选设计",
    "revise_feedback_wording": "调整方案文档措辞",
    "synthesize": "融合互补方案",
    "feasibility_gate": "筛查硬约束",
    "respond": "提案者回应异议",
    "revise_option": "修订候选方案",
    "revise_option_design": "落实提案者的设计修改",
    "review_revision": "独立复核异议",
    "convergence_check": "检查协商进展",
    "review_reserve": "启用备选方案",
    "decision_gate": "核对正式设计决策",
    "adjudicate": "内部裁决",
    "requirement_trace": "建立需求来源追踪",
    "internal_resolution": "Agent 处理方案取舍",
    "proposal_confirm": "确认推荐方案",
    "reopen_discussion": "按用户意见重新论证",
    "scope_validate": "校验冻结范围",
    "scope_repair": "局部修复",
    "requirements_spec": "整理需求规格",
    "requirements_confirm": "确认需求基线",
    "engineering_design": "整理设计规格",
    "design_confirm": "确认设计规格",
    "task_decompose": "PM 分解开发任务",
    "plan_review": "独立评审任务计划",
    "plan_repair": "自动定位并修复计划问题",
    "plan_confirm": "确认任务与编排",
    "orchestrate": "生成执行编排",
    "task_execute": "执行开发任务",
    "task_review": "独立检查交付物",
    "task_update": "更新任务看板",
    "project_plan": "规划软件项目",
    "project_probe": "核对实现方向",
    "project_clarify": "确认实现方向",
    "project_review_clarify": "确认构建中的取舍",
    "project_file": "生成项目文件",
    "project_patch": "局部修订项目文件",
    "project_html_tail": "补齐页面交互逻辑",
    "project_test_outline": "规划测试分组",
    "project_test_case": "生成测试分组",
    "project_review": "审查项目实现",
    "project_verify": "运行项目验收",
    "project_runtime_repair": "定位运行失败并规划修复",
    "project_build": "写入项目目录",
    "design_probe": "规划技术设计",
    "design_clarify": "澄清关键问题",
    "report_scope": "编写详细需求",
    "report_architecture": "设计架构与接口",
    "report_delivery": "编写实施与验收计划",
    "report_tests": "设计验收测试",
    "report_recheck": "复核设计修订",
    "report_review": "复核技术设计",
    "technical_report": "汇总技术报告",
    "chat_frame": "理解输入",
    "input": "提交想法",
    "frame": "明确目标",
    "diverge": "独立构思",
    "cluster": "合并方案",
    "shortlist": "筛选方案",
    "critique": "审查方案",
    "critique_assumption": "补查关键假设",
    "resolve": "处理分歧",
    "score": "独立评分",
    "select": "选择方案",
    "draft": "起草方案",
    "signoff": "签署方案",
    "hard_block_review": "复核硬性缺陷",
    "revise": "修订方案",
    "budget": "达到预算上限",
    "stop": "保留部分结果",
}
SIGNOFF = {
    "approve": "认可可执行", "accept_with_reservation": "保留意见接受",
    "conditional": "有条件接受", "dissent": "设计取舍异议", "block": "硬性阻断", "reject": "不同意",
}
STANCE = {
    "support": "支持",
    "conditional": "有条件支持",
    "oppose": "反对",
    "abstain": "保留意见",
    "agree": "同意",
}
ISSUE_KIND = {
    "factual": "事实待核查", "technical": "技术风险", "requirement": "需求异议",
    "value": "目标取舍", "resource": "资源估算", "tradeoff": "方案权衡",
}
ISSUE_STATUS = {
    "adjudicated": "已内部裁决", "deferred": "已登记后续",
    "open": "待处理",
    "needs_evidence": "待补材料",
    "needs_human": "待你决定",
    "resolved": "已处理",
    "retained": "保留分歧",
    "proposed": "已回应",
    "awaiting_evidence": "等待证据",
    "awaiting_review": "等待复核",
    "rejected": "异议经复核不成立",
    "waived": "人工接受剩余风险",
    "escalated": "等待人工裁决",
}
EVIDENCE = {
    "unverified": "待核查",
    "supported": "材料支持",
    "refuted": "材料反驳",
    "inconclusive": "材料不足",
    "defer": "保留待核查",
}
CALL_STATUS = {
    "cached": "已复用",
    "ok": "成功",
    "pending": "请求中",
    "unknown": "结果未知",
    "request_error": "请求失败",
    "rejected": "服务端拒绝",
    "invalid_output": "输出未通过校验",
}
REFS = {"OPT": "方案", "ASM": "假设", "OBJ": "异议", "CLM": "观点", "EVD": "证据", "DEC": "决定"}
_LABEL = re.compile(r"\b(OPT|ASM|OBJ|CLM|EVD|DEC)-([0-9]+(?:-[0-9]+)?)")
_WORDS = {
    "Proposal": "论证方案",
    "Idea": "想法",
    "Token": "词元",
    "DeepSeek": "深度求索",
    "needs_evidence": "待补材料",
    "needs_human": "待你决定",
    "unverified": "待核查",
    "inconclusive": "材料不足",
    "supported": "材料支持",
    "refuted": "材料反驳",
    "resolved": "已处理",
    "retained": "保留分歧",
    "open": "待处理",
}
_WORD = re.compile(r"(?<![A-Za-z_])(" + "|".join(_WORDS) + r")(?![A-Za-z_])")


def zh(text: str) -> str:
    return _WORD.sub(
        lambda m: _WORDS[m[0]],
        _LABEL.sub(
            lambda m: f"{REFS[m[1]]} {m[2]}",
            text,
        ),
    )


def decision_text(decision: Decision) -> str:
    value = decision.value
    if decision.kind == "adjudicate" and (option := value.get("option_id")):
        version = value.get("option_version")
        target = f"{option}@v{version}" if version is not None else option
        issues = "、".join(value.get("issue_ids", []))
        return zh(f"{target} · {issues}" if issues else target)
    if "reply" in value:
        question = value.get("question")
        return zh(f"{question} → {value['reply']}" if question else value["reply"])
    if "option_id" in value:
        return zh(value["option_id"])
    if "option_ids" in value:
        return zh("、".join(value["option_ids"]))
    if "choice" in value:
        return zh(value["choice"])
    if "verdict" in value:
        return EVIDENCE.get(value["verdict"], "已记录核查意见")
    return zh(decision.reason)


def ranking_rows(rows: list[dict]) -> list[dict]:
    return [
        {
            "候选方案": f"{zh(row['option_id'])} · {zh(row['title'])}",
            "综合评分": "资料不足" if row["score"] is None else f"{row['score']:.2f}",
            "支持比例": f"{row['consensus']:.0%}",
        }
        for row in rows
    ]

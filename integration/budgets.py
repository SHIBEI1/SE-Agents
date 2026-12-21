from __future__ import annotations

from integration.schemas import BudgetPhase, StageBudget

FULL_BUDGET = {"max_calls": 100, "max_tokens": 800_000,
               "validation_reserve_fraction": 0.25}

PHASE_TASKS: dict[BudgetPhase, tuple[str, ...]] = {
    "problem": ("chat_frame", "problem_explore", "problem_definition"),
    "exploration": ("diverge", "synthesize", "semantic_cluster", "supplement_divergence", "feasibility_gate"),
    "negotiation": ("critique", "critique_assumption", "respond", "review_revision", "hard_block_review",
                    "feedback_impact", "revise_feedback_option", "revise_feedback_wording",
                    "revise_option_design"),
    "trade_study": ("score", "score_feedback", "signoff", "revise"),
    "refinement": ("scope_refine",),
    "specification": ("scope_repair", "requirements_spec", "requirement_trace", "engineering_design", "report_scope",
                      "report_architecture", "report_tests", "report_review", "report_recheck", "report_delivery",
                      "benchmark_direct_spec"),
}
TASK_PHASE = {task: phase for phase, tasks in PHASE_TASKS.items() for task in tasks}
PHASE_TASKS["recommendation"] = tuple(task for task, phase in TASK_PHASE.items() if phase != "specification")
PHASE_LABELS: dict[BudgetPhase, str] = {
    "problem": "问题探索", "exploration": "方案发散与约束筛查", "negotiation": "协商与复核",
    "trade_study": "评分与签署", "specification": "规格生成",
    "refinement": "单方案细化", "recommendation": "首份推荐",
}


def default_stage_budgets() -> dict[BudgetPhase, StageBudget]:
    # 单次请求另受 max_context_tokens 限制。以下阶段预算仍需容纳多个角色、多轮修订、
    # 异议与裁决。原先 90k/100k 的硬上限在「确定方案 → 生成设计规格」这一段太紧：签署阶段撞顶
    # 就会 BUDGET_EXHAUSTED 停机，流程走不到规格生成。这里提高协商、评分签署与规格三段的
    # Token 上限，使默认完整流程（app/CLI 均为 800k 总预算）能真正跑到生成设计规格；
    # 各阶段合计仍低于总预算，总预算与调用次数上限依旧生效。
    return {
        "problem": StageBudget(max_calls=20, max_tokens=70_000),
        "exploration": StageBudget(max_calls=36, max_tokens=140_000),
        "negotiation": StageBudget(max_calls=36, max_tokens=160_000),
        "trade_study": StageBudget(max_calls=32, max_tokens=220_000),
        "refinement": StageBudget(max_calls=3, max_tokens=30_000),
        "specification": StageBudget(max_calls=24, max_tokens=160_000),
    }

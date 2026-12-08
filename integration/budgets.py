from __future__ import annotations

from integration.schemas import BudgetPhase, StageBudget

PHASE_TASKS: dict[BudgetPhase, tuple[str, ...]] = {
    "problem": ("chat_frame", "problem_explore", "problem_definition"),
    "exploration": ("diverge", "synthesize", "semantic_cluster", "supplement_divergence", "feasibility_gate"),
    "negotiation": ("critique", "critique_assumption", "respond", "review_revision", "hard_block_review",
                    "feedback_impact", "revise_feedback_option", "revise_feedback_wording",
                    "revise_option_design"),
    "trade_study": ("score", "score_feedback", "signoff", "revise"),
    "specification": ("requirements_spec", "requirement_trace", "engineering_design", "report_scope",
                      "report_architecture", "report_tests", "report_review", "report_delivery",
                      "benchmark_direct_spec"),
}
TASK_PHASE = {task: phase for phase, tasks in PHASE_TASKS.items() for task in tasks}
PHASE_TASKS["recommendation"] = tuple(task for task, phase in TASK_PHASE.items() if phase != "specification")
PHASE_LABELS: dict[BudgetPhase, str] = {
    "problem": "问题探索", "exploration": "方案发散与约束筛查", "negotiation": "协商与复核",
    "trade_study": "评分与签署", "specification": "规格生成",
    "recommendation": "首份推荐",
}


def default_stage_budgets() -> dict[BudgetPhase, StageBudget]:
    return {
        "problem": StageBudget(max_calls=20, max_tokens=70_000),
        "exploration": StageBudget(max_calls=36, max_tokens=110_000),
        "negotiation": StageBudget(max_calls=36, max_tokens=100_000),
        "trade_study": StageBudget(max_calls=32, max_tokens=90_000),
        "specification": StageBudget(max_calls=24, max_tokens=100_000),
    }

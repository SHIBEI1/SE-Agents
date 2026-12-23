from __future__ import annotations

from decimal import Decimal

from integration.schemas import BudgetPhase, StageBudget

BUILD_TASKS: tuple[str, ...] = (
    "project_probe", "project_plan", "project_file", "project_patch", "project_review", "project_runtime_repair",
    "project_html_tail", "project_test_outline", "project_test_case",
)
# Legacy presets for existing records and explicitly budgeted experiments.
BUILD_BUDGET = {"max_calls": 140, "max_tokens": 1_200_000}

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


def optional_limits(tokens: int, price: float, amount: float) -> dict:
    """Translate a user-supplied per-million rate into a conservative token ceiling."""
    if amount:
        if price <= 0:
            raise ValueError("设置费用上限时请填写每百万 Token 的估算单价。")
        equivalent = int(Decimal(str(amount)) * 1_000_000 / Decimal(str(price)))
        if equivalent < 1:
            raise ValueError("费用上限不足以支付一个 Token。")
        tokens = min(tokens, equivalent) if tokens else equivalent
    return {"max_tokens": tokens or None, "token_price_per_million": price or None}


def specification_ceiling(total: int, fraction: float, other_usage: int, baseline: int) -> int:
    """Leave room for decomposition and review; the overall limit still applies."""
    return min(total, max(baseline, total - other_usage - int(total * fraction)))


def default_stage_budgets() -> dict[BudgetPhase, StageBudget]:
    # 规格阶段需要同时容纳已结算的报告用量和下一次设计请求预留。
    # 真实记录峰值为 106266 + 74008，阶段合计保持在完整流程的 800000 以内。
    return {
        "problem": StageBudget(max_calls=20, max_tokens=70_000),
        "exploration": StageBudget(max_calls=36, max_tokens=130_000),
        "negotiation": StageBudget(max_calls=36, max_tokens=160_000),
        "trade_study": StageBudget(max_calls=32, max_tokens=220_000),
        "refinement": StageBudget(max_calls=3, max_tokens=30_000),
        "specification": StageBudget(max_calls=24, max_tokens=190_000),
    }

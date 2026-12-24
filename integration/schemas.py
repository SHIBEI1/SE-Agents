from __future__ import annotations

import hashlib
import json
import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from integration.planning import Engineering, VerificationCase

ModelGroup = Literal["DRAFT", "REVIEW", "CODE"]
Role = Literal["pm", "user", "tech", "devil"]
ROLES: tuple[Role, ...] = ("pm", "user", "tech", "devil")
ROLE_NAMES = {"pm": "产品经理", "user": "用户研究员", "tech": "技术架构师", "devil": "质疑者"}
WEIGHTS = {"value": 0.30, "feasibility": 0.25, "cost": 0.15, "fit": 0.15, "risk": 0.15}
DIMENSIONS = {
    "value": "用户价值",
    "feasibility": "技术可行性",
    "cost": "成本可承受性",
    "fit": "差异化与场景适配",
    "risk": "风险可控性",
}
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2400)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Grade = Annotated[int, Field(strict=True, ge=1, le=5)]


def canonical(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)


BudgetPhase = Literal["problem", "exploration", "negotiation", "trade_study", "refinement", "specification", "recommendation"]
MAX_MODEL_CALLS = 200


class StageBudget(Record):
    use_unspent_tokens: bool = Field(default=False, exclude_if=lambda value: not value)
    max_calls: int | None = Field(default=None, ge=1, le=MAX_MODEL_CALLS)
    max_tokens: int | None = Field(default=None, ge=1)


class RunConfig(Record):
    deliberation_tier: Literal["auto", "direct", "modular", "deliberate"] = "auto"
    max_context_tokens: int = Field(default=48_000, ge=1)
    plan_quality: bool = True
    mode: Literal["mock", "deepseek", "api"] = "mock"
    chat_mode: bool = False
    technical_mode: bool = False
    explicit_spec_approval: bool = Field(default=False, exclude_if=lambda value: not value)
    stop_after_design: bool = False
    workflow_mode: Literal["legacy", "full", "planning"] = "legacy"
    internal_deliberation: bool = False
    # 自主需求入口：用户只给一句话，多智能体自主补全范围；前置的范围澄清不打断用户，
    # 而是采用合理默认并记录为待确认项，在末端的唯一一次确认里集中展示。
    # 默认关闭以保留既有“前置人工澄清”语义；完整流程入口显式开启。
    autonomous_intake: bool = False
    # 人工引导漏斗：在方向筛选(shortlist)、方案选择(select)、取舍确认(decision_gate)
    # 三个关键节点引入人工决策，并把已确认的范围/决策锁定，后续讨论不得自动推翻。
    # 与 autonomous_intake 正交：漏斗管“在哪些点让人拍板”，自主入口管“前置澄清是否打断”。
    human_funnel: bool = False
    # 待验证条件人工书面确认：条件性规格不再裸停在 partial，而是停下请人逐条书面确认
    # 数据来源/授权的合法依据；确认被登记为 supported 证据并重新评估收敛，合法放行实施。
    # 门禁本身不放宽——仍要求 supported 证据，只是把门禁需要的“人”正式补进来。
    # 默认关闭以保留既有“条件性规格保留待验证项”的语义；完整流程入口显式开启。
    condition_attestation: bool = Field(default=False, exclude_if=lambda value: not value)
    funnel_target: int = Field(default=8, ge=1, le=8)
    max_issue_revisions: int = Field(default=2, ge=1, le=6)
    max_option_revisions: int = Field(default=2, ge=0, le=6)
    scope_patch_tokens: int = Field(default=8192, ge=1, le=32000)
    max_scope_repairs: int = Field(default=2, ge=0, le=3)
    max_reopens: int = Field(default=2, ge=0, le=5)

    decision_policy: bool = Field(default=False, exclude_if=lambda value: not value)
    validation_reserve_calls: int = Field(default=4, ge=0, le=16)
    validation_reserve_fraction: float = Field(default=0.15, ge=0, le=0.5)
    min_design_score: float = Field(default=2.0, ge=1, le=5)
    max_parallel_tasks: int = Field(default=2, ge=1, le=4)
    model: ShortText = "deepseek-flash"
    base_url: str | None = None
    build_max_calls: int | None = Field(default=None, ge=1)
    build_max_tokens: int | None = Field(default=None, ge=1)
    budget_version: Literal[2] = 2
    token_price_per_million: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    max_calls: int | None = Field(default=None, ge=1, le=MAX_MODEL_CALLS)
    max_tokens: int | None = Field(default=None, ge=1)
    max_seconds: int | None = Field(default=None, ge=1)
    project_file_timeout_seconds: int = Field(default=180, ge=30, le=600)
    auto_expand_budget: bool | None = None
    practical_review: bool | None = None
    max_output_tokens: int = Field(default=4096, ge=256, le=8192)
    concurrency: int = Field(default=2, ge=1, le=4)
    max_draft_revisions: int = Field(default=1, ge=0, le=1)
    max_negotiation_rounds: int = Field(default=3, ge=1, le=6)
    max_stalled_rounds: int = Field(default=2, ge=1, le=6)
    min_consensus: float = Field(default=0.75, gt=0, le=1)
    # 协商停滞时把未解决的技术类重大异议升级为人工裁决出口（避免弱模型下无解裸停）。
    # 默认关闭以保留“诚实停滞为 partial”的既有语义；真实模型演示可显式开启。
    escalate_on_stall: bool = False
    deliberation_mode: Literal["complete", "negotiation", "baseline"] = "complete"
    evaluation_only: bool = False
    recommendation_trial: bool = Field(default=False, exclude_if=lambda value: not value)
    phase_models: dict[BudgetPhase, ShortText] = Field(default_factory=dict, exclude_if=lambda value: not value)
    task_models: dict[str, ShortText] = Field(default_factory=dict, exclude_if=lambda value: not value)
    max_problem_rounds: int = Field(default=2, ge=1, le=4)
    max_supplement_rounds: int = Field(default=2, ge=0, le=4)
    min_distinct_options: int = Field(default=3, ge=1, le=5)
    max_review_candidates: int = Field(default=3, ge=1, le=8)
    max_initial_options_per_role: int = Field(default=2, ge=1, le=3)
    max_score_rounds: int = Field(default=2, ge=1, le=3)
    min_grade_spread: int = Field(default=2, ge=2, le=4)
    stage_budgets: dict[BudgetPhase, StageBudget] = Field(default_factory=dict)
    weights: dict[str, float] = Field(default_factory=lambda: WEIGHTS.copy())

    @property
    def uses_funnel(self) -> bool:
        return (self.human_funnel and self.workflow_mode == "full"
                and self.deliberation_mode == "complete" and not self.evaluation_only)

    @property
    def uses_condition_attestation(self) -> bool:
        return self.condition_attestation and self.workflow_mode == "full" and not self.evaluation_only

    @property
    def uses_practical_review(self) -> bool:
        if self.practical_review is not None:
            return self.practical_review
        return self.mode != "mock" and self.workflow_mode == "full"

    @property
    def negotiation_limit(self) -> int:
        return 1 if self.uses_practical_review else self.max_negotiation_rounds

    @property
    def initial_candidate_limit(self) -> int:
        if self.uses_funnel:
            return min(self.max_initial_options_per_role, (self.funnel_target + 3) // 4)
        return 1 if self.uses_practical_review else self.max_initial_options_per_role

    @model_validator(mode="after")
    def validate_weights(self) -> RunConfig:
        if (
            self.weights.keys() != WEIGHTS.keys()
            or any(not math.isfinite(weight) or weight < 0 for weight in self.weights.values())
            or not math.isclose(sum(self.weights.values()), 1, abs_tol=1e-9)
        ):
            raise ValueError("评分权重必须包含五个维度，非负且总和为 1")
        return self


class Frame(Record):
    audience: Text
    goal: Text
    constraints: Text


class FrameNotes(Record):
    audience: Text | None = None
    goal: Text | None = None
    constraints: Text | None = None


ProblemCategory = Literal[
    "statement", "stakeholders", "scenarios", "pain_points", "goals", "non_goals",
    "hard_constraints", "soft_constraints", "preferences", "assumptions", "success_criteria",
]


class ProblemObservation(Record):
    category: ProblemCategory
    text: Text
    origin: Literal["user", "inference", "hypothesis"]
    source_ids: list[str] = Field(min_length=1, max_length=8)
    quote: str | None = None
    inference_reason: Text | None = Field(default=None, exclude_if=lambda value: value is None)


class ProblemEntry(ProblemObservation):
    id: str

    @property
    def adjustable(self) -> bool:
        return self.origin != "user"


class ProblemFrame(Record):
    problem_id: str
    version: int = Field(ge=1)
    problem_statement: ProblemEntry
    stakeholders: list[ProblemEntry]
    scenarios: list[ProblemEntry]
    pain_points: list[ProblemEntry]
    goals: list[ProblemEntry]
    non_goals: list[ProblemEntry]
    hard_constraints: list[ProblemEntry]
    soft_constraints: list[ProblemEntry]
    preferences: list[ProblemEntry]
    assumptions: list[ProblemEntry]
    success_criteria: list[ProblemEntry]
    source_ids: list[str]


class ExplorationChoice(Record):
    id: str
    label: ShortText
    mechanism: Text


class ExplorationDimension(Record):
    id: str
    label: ShortText
    reason: Text
    choices: list[ExplorationChoice] = Field(min_length=2, max_length=5)


ExplorationStrategy = Literal[
    "conservative", "innovative", "user_centric", "reverse", "combinational", "evidence_driven",
]


class StrategyAllocation(Record):
    role: Role
    strategy: ExplorationStrategy
    phase: Literal["diverge", "synthesize", "supplement_divergence"]
    problem_id: str
    problem_version: int
    round_number: int
    focus: dict[str, str]
    reason: Text


class DivergenceQuality(Record):
    candidate_ids: list[str]
    missing_problem_ids: list[str]
    uncovered_dimension_ids: list[str]
    incomplete_option_ids: list[str]
    unverified_assumption_ids: list[str]
    distinct_count: int
    target_count: int
    new_contributions: int
    feasibility_failures: list[str]
    coverage_by_problem: dict[str, list[str]]
    coverage_by_dimension: dict[str, list[str]]
    reason: Text
    needs_supplement: bool


class SemanticRelation(Record):
    left_id: str
    right_id: str
    relationship: Literal["DUPLICATE", "COMPLEMENTARY", "DISTINCT", "CONFLICTING"]
    rationale: Text
    feature_matches: list[tuple[int, int]] = Field(default_factory=list, max_length=8)
    left_version: int = Field(default=1, ge=1)
    right_version: int = Field(default=1, ge=1)


class AssumptionSeed(Record):
    statement: Text
    critical: bool
    verification_plan: Text


class OptionSeed(Record):
    audience: ShortText | None = Field(default=None, exclude_if=lambda x: x is None)
    scenario: ShortText | None = Field(default=None, exclude_if=lambda x: x is None)
    data_dependency: Text | None = Field(default=None, exclude_if=lambda x: x is None)
    title: ShortText
    approach: Text
    value: Text
    features: list[Text] = Field(min_length=1, max_length=8)
    limitations: Text
    assumptions: list[AssumptionSeed] = Field(max_length=3)
    exploration_choices: dict[str, str] = Field(default_factory=dict)
    addressed_problem_ids: list[str] = Field(default_factory=list, max_length=24)
    benefits: list[Text] = Field(default_factory=list, max_length=5)
    estimated_cost: Text | None = None
    implementation_path: list[Text] = Field(default_factory=list, max_length=6)
    validation_plan: Text | None = None


class Divergence(Record):
    options: list[OptionSeed] = Field(max_length=3)
    note: Text


class Assumption(AssumptionSeed):
    id: str
    option_id: str
    status: Literal["unverified", "supported", "refuted", "inconclusive"] = "unverified"
    evidence_ids: list[str] = Field(default_factory=list)


class Claim(Record):
    id: str
    author: Role
    option_id: str
    rationale: Text
    option_version: int = Field(default=1, ge=1)


ConstraintStatus = Literal["PASS", "FAIL", "UNKNOWN"]


class ConstraintCheck(Record):
    constraint_id: str
    result: ConstraintStatus
    rationale: Text
    basis: Literal["design", "evidence", "unverified"]
    evidence_ids: list[str] = Field(default_factory=list)


class Option(OptionSeed):
    id: str
    claim_ids: list[str]
    assumptions: list[Assumption]
    version: int = Field(default=1, ge=1)
    parent_option_ids: list[str] = Field(default_factory=list)
    parent_versions: dict[str, int] = Field(default_factory=dict)
    change_reason: str = ""
    status: Literal["active", "merged", "superseded", "rejected", "conditional", "selected"] = (
        "active"
    )
    elimination_reason: str | None = None
    hard_constraint_results: list[ConstraintCheck] = Field(default_factory=list)
    merged_into: str | None = None
    inherited_limitations: list[Text] = Field(default_factory=list)


class Review(Record):
    claim_id: str
    stance: Literal["agree", "oppose", "conditional"]
    reason: Text


class ObjectionSeed(Record):
    option_id: str
    assumption_id: str | None = None
    kind: Literal["factual", "technical", "requirement", "value", "resource", "tradeoff"]
    severity: Literal["major", "minor"]
    reason: Text
    action: Text
    basis_ids: list[str] = Field(default_factory=list, max_length=8, exclude_if=lambda value: not value)
    hard_block_quote: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    preference_only: bool = Field(default=False, exclude_if=lambda value: not value)


ObjectionStatus = Literal[
    "open", "proposed", "awaiting_evidence", "awaiting_review", "resolved", "retained",
    "rejected", "waived", "escalated", "needs_evidence", "needs_human", "adjudicated", "deferred",
]


class ObjectionTransition(Record):
    from_status: ObjectionStatus
    to_status: ObjectionStatus
    rationale: Text
    actor: Role | Literal["program", "human", "demo"]
    evidence_ids: list[str] = Field(default_factory=list)
    option_version: int = Field(ge=1)
    created_at: float


class Objection(ObjectionSeed):
    category: str = ""
    affected_sections: list[str] = Field(default_factory=list)
    assigned_to: Role | None = None
    reviewer: Role | None = None
    revision_count: int = 0
    created_round: int = 0
    resolved_round: int | None = None
    reports: list[dict] = Field(default_factory=list)

    id: str
    author: Role | Literal["program"]
    status: ObjectionStatus = "open"
    decision_id: str | None = None
    evidence_id: str | None = None
    option_version: int = Field(default=1, ge=1)
    target_ids: list[str] = Field(default_factory=list)
    contributors: list[Role] = Field(default_factory=list, exclude_if=lambda value: not value)
    transitions: list[ObjectionTransition] = Field(default_factory=list)
    blocking_level: Literal["P0", "P1", "P2", "P3"] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    decision_owner: Literal["agent", "decision_owner", "user"] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    reversible: bool = Field(default=True, exclude_if=lambda value: value)
    requires_user_input: bool = Field(default=False, exclude_if=lambda value: not value)


class Critique(Record):
    reviews: list[Review] = Field(max_length=80)
    objections: list[ObjectionSeed] = Field(max_length=80)
    checked_assumptions: list[str] = Field(default_factory=list, max_length=60)


class CritiqueBatch(Critique):
    reviews: list[Review] = Field(max_length=16)
    objections: list[ObjectionSeed] = Field(max_length=16)


class AssumptionReview(Record):
    reason: Text
    action: Text


class Scores(Record):
    value: Grade | None
    feasibility: Grade | None
    cost: Grade | None
    fit: Grade | None
    risk: Grade | None


class ScoreReasons(Record):
    value: Text
    feasibility: Text
    cost: Text
    fit: Text
    risk: Text


class Assessment(Record):
    option_id: str
    scores: Scores
    reasons: ScoreReasons
    stance: Literal["support", "conditional", "oppose", "abstain"]
    rationale: Text
    condition_ids: list[str] = Field(default_factory=list)
    option_version: int = Field(default=1, ge=1)


class Scorecard(Record):
    assessments: list[Assessment] = Field(min_length=1, max_length=14)


class ScoreDimensionSummary(Record):
    mean: float | None
    minimum: Grade | None
    maximum: Grade | None
    missing_roles: list[Role]


class ScoreSummary(Record):
    option_id: str
    option_version: int
    dimensions: dict[str, ScoreDimensionSummary]
    opposition: dict[Role, str]
    conditions: dict[Role, list[str]]
    disagreements: dict[str, list[Role]]


class ScoreChange(Record):
    role: Role
    option_id: str
    option_version: int
    prior_version: int
    round_number: int
    before: Assessment
    after: Assessment
    changed_dimensions: list[str]
    reason: Text
    basis_quote: str | None = None
    original_quote: Text | None = None
    interpretation: Text | None = None
    source_id: Text | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class Tradeoff(Record):
    issue_id: ShortText
    choice: Text
    rationale: Text


class TradeoffDecisions(Record):
    decisions: list[Tradeoff] = Field(max_length=32)


class Signoff(Record):
    verdict: Literal["approve", "accept_with_reservation", "conditional", "dissent", "block", "reject"]
    reason: Text
    condition_ids: list[str] = Field(default_factory=list)
    basis_ids: list[str] = Field(default_factory=list, max_length=8, exclude_if=lambda value: not value)
    design_quote: Text | None = Field(default=None, exclude_if=lambda value: value is None)
    repair: Text | None = Field(default=None, exclude_if=lambda value: value is None)


class ReviewBinding(Record):
    role: Role
    option_id: str
    option_version: int
    snapshot: str
    dependencies: str
    review_digest: str
    reused_from: str | None = None


class DraftRevision(Record):
    changes: list[Text] = Field(min_length=1, max_length=5)
    rationale: Text


class Decision(Record):
    id: str
    kind: Literal[
        "frame", "shortlist", "resolve", "select", "stop", "design_clarify",
        "project_clarify", "project_review_clarify",
        "proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm", "plan_repair", "adjudicate", "funnel_tradeoff", "funnel_reopen",
        "funnel_assumption", "condition_attest",
    ]
    value: dict
    reason: Text
    actor: Literal["human", "demo", "agent", "orchestrator"]
    answered_at: float


class Evidence(Record):
    constraint_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    option_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    option_version: int | None = Field(default=None, exclude_if=lambda v: v is None)
    id: str
    source: Text
    excerpt: Text
    judgment: Literal["supported", "refuted", "inconclusive"]


class DiscussionEvent(Record):
    id: str
    author: Role | Literal["program", "human", "demo"]
    round_id: int = Field(ge=0)
    type: Literal[
        "PROPOSE", "SUPPORT", "CHALLENGE", "COUNTER", "EXTEND", "COMBINE", "RESPOND",
        "REVISE", "EVIDENCE", "ACCEPT", "REJECT",
    ]
    relation: Literal[
        "supports", "attacks", "responds_to", "revises", "combines", "resolves", "derives_from",
    ]
    target_ids: list[str] = Field(min_length=1)
    option_id: str
    option_version: int = Field(ge=1)
    content: Text
    rationale: Text
    evidence_ids: list[str] = Field(default_factory=list)
    created_at: float


class DesignDecision(Record):
    id: str
    title: Text
    context: Text
    considered_options: dict[str, int]
    selected_option: str
    option_version: int = Field(ge=1)
    rejected_options: dict[str, str]
    rationale: Text
    tradeoffs: list[str] = Field(default_factory=list)
    source_claim_ids: list[str]
    source_decision_ids: list[str] = Field(default_factory=list)
    objection_ids: list[str]
    evidence_ids: list[str]
    affected_requirement_ids: list[str] = Field(default_factory=list)
    consequences: list[str] = Field(default_factory=list)
    remaining_risks: list[str] = Field(default_factory=list)
    status: Literal["proposed", "approved", "superseded"] = "proposed"
    affected_roles: list[Role] = Field(default_factory=list, exclude_if=lambda value: not value)
    approved_by: str | None = None
    version: int = Field(default=1, ge=1)


class RequirementLink(Record):
    requirement_id: str
    source_ids: list[str] = Field(min_length=1, max_length=12)
    rationale: Text


class RequirementTrace(Record):
    source_hash: str = Field(default="", exclude_if=lambda value: not value)
    spec_hash: str
    links: list[RequirementLink]
    unresolved_conditions: dict[str, str] = Field(default_factory=dict)


ConvergenceStatus = Literal[
    "CONTINUE", "CONVERGED", "ADJUDICATED", "CONDITIONAL", "HUMAN_REQUIRED", "STAGNATED",
    "BUDGET_EXHAUSTED", "INFEASIBLE",
]


class ConvergenceResult(Record):
    status: ConvergenceStatus
    reason: Text
    option_id: str | None = None
    option_version: int | None = None
    pending_ids: list[str] = Field(default_factory=list)


class DeliberationPause(Record):
    build: bool = Field(default=False, exclude_if=lambda value: not value)
    kind: Literal["tokens", "calls", "seconds", "rounds", "graph_steps"]
    phase: BudgetPhase | None = None


class CandidateDeliberation(Record):
    option_version: int = Field(ge=1)
    blocking_ids: list[str] = Field(default_factory=list)
    verified_ids: list[str] = Field(default_factory=list)
    stalled_rounds: int = Field(default=0, ge=0)
    scoring_eligible: bool = False


class ScopeChoice(Record):
    id: ShortText
    label: ShortText
    disposition: Literal["required", "excluded", "deferred"]


class ProductTradeoff(Record):
    decision_id: ShortText
    feature: ShortText
    title: ShortText
    description: Text
    options: list[ScopeChoice] = Field(min_length=2, max_length=3)
    recommended_option: ShortText
    recommendation_reason: Text
    user_impact: Text
    cost_impact: Text
    risk_impact: Text

    @model_validator(mode="after")
    def distinct(self):
        ids = {o.id for o in self.options}
        if (self.recommended_option not in ids or len(ids) != len(self.options)
                or len({o.label for o in self.options}) != len(ids)
                or len({o.disposition for o in self.options}) != len(ids)):
            raise ValueError("取舍选项和范围影响须不同，推荐须来自有效选项")
        return self


class ScopeDraft(Record):
    required: list[ShortText] = Field(min_length=1, max_length=16)
    deferred: list[ShortText] = Field(default_factory=list, max_length=16)
    flow: Text
    data_sources: Text
    risks: Text
    tradeoffs: list[ProductTradeoff] = Field(max_length=5)


class ScopeBaseline(Record, frozen=True):
    baseline_id: str
    version: int
    scope_hash: str
    frozen_option: str
    frozen_version: int
    required_features: tuple[tuple[str, str], ...]
    excluded_features: tuple[tuple[str, str], ...]
    deferred_features: tuple[tuple[str, str], ...]
    decision_refs: tuple[str, ...]


class ValidationIssue(Record):
    code: str
    severity: Literal["scope", "core", "note"]
    artifact_type: str
    description: str
    field_path: str = ""
    feature_id: str = ""
    repair_action: str = ""
    blocking: bool = True


class FunnelSnapshot(Record):
    stage: str
    round: int
    active_candidates: list[str]
    versions: dict[str, int]
    direction_frozen: bool
    scope_frozen: bool
    decision_ref: str
    timestamp: float
    features: dict[str, list[str]]
    scope_hash: str = Field(default="", exclude_if=lambda v: not v)
    registry_hash: str = Field(default="", exclude_if=lambda v: not v)
    negotiation_round: int
    score_round: int


class FunnelState(Record):
    """人工引导漏斗的收敛状态：记录每轮人工缩小后的决策空间。

    active_candidates 每轮必须单调收缩（是上一轮的子集）；被淘汰的候选不再进入讨论。
    locked_decisions 是人工已确认的产品方向/功能范围，后续讨论不得自动推翻。
    """

    current_stage: str = "directions"
    initial_candidates: list[str] = Field(default_factory=list)
    elimination_reasons: dict[str, str] = Field(default_factory=dict)
    user_preferences: list[str] = Field(default_factory=list)
    required_features: list[ShortText] = Field(default_factory=list)
    deferred_features: list[ShortText] = Field(default_factory=list)
    excluded_features: list[ShortText] = Field(default_factory=list)
    direction_frozen: bool = False
    scope_frozen: bool = False
    baseline: ScopeBaseline | None = Field(default=None, exclude_if=lambda v: v is None)
    pending_draft: dict | None = None
    legacy_documents: list[str] = Field(default_factory=list)
    spec_status: Literal["DRAFT", "VALIDATING", "FROZEN", "FROZEN_WITH_NOTES", "BLOCKED"] = "DRAFT"
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def scope_status(self):
        return "FROZEN" if self.scope_frozen and self.baseline else "DRAFT"

    stage_snapshots: list[FunnelSnapshot] = Field(default_factory=list)
    feature_registry: dict[str, dict] = Field(default_factory=dict, exclude_if=lambda v: not v)
    scope_draft: ScopeDraft | None = None
    reopen_history: list[dict] = Field(default_factory=list)
    repairs: list[dict] = Field(default_factory=list)
    round: int = Field(default=0, ge=0, le=3)
    active_candidates: list[str] = Field(default_factory=list)
    eliminated_candidates: list[str] = Field(default_factory=list)
    locked_decisions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    allow_new_candidates: bool = False
    decision_refs: list[str] = Field(default_factory=list)


class Deliberation(Record):
    selected_tier: Literal["direct", "modular", "deliberate"] | None = Field(default=None, exclude_if=lambda v: v is None)
    tier_rationale: str = Field(default="", exclude_if=lambda v: not v)
    issue_limit: int = 2
    review_policy_version: int = 0
    post_build_validation_ids: list[str] = Field(default_factory=list)
    practical_review: bool = Field(default=False, exclude_if=lambda value: not value)
    generation: int = Field(default=1, ge=1)
    delegated_decisions: bool = Field(default=False, exclude_if=lambda value: not value)
    frozen_option: str | None = Field(default=None, exclude_if=lambda value: value is None)
    frozen_version: int | None = Field(default=None, exclude_if=lambda value: value is None)
    hard_review_attempts: dict[str, int] = Field(default_factory=dict, exclude_if=lambda value: not value)
    hard_claim_reviews: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    reserve_review_count: int = Field(default=0, ge=0, exclude_if=lambda value: not value)
    review_bindings: dict[Role, ReviewBinding] = Field(default_factory=dict, exclude_if=lambda value: not value)
    review_reuse: list[ReviewBinding] = Field(default_factory=list, exclude_if=lambda value: not value)
    review_source: dict[Role, ReviewBinding] = Field(default_factory=dict, exclude_if=lambda value: not value)
    prior_signoffs: dict[Role, Signoff] = Field(default_factory=dict, exclude_if=lambda value: not value)
    option_history: list[Option] = Field(default_factory=list)
    events: list[DiscussionEvent] = Field(default_factory=list)
    design_decisions: list[DesignDecision] = Field(default_factory=list)
    trace: RequirementTrace | None = None
    convergence: ConvergenceResult | None = None
    pause: DeliberationPause | None = None
    negotiation_round: int = Field(default=0, ge=0)
    stalled_rounds: int = Field(default=0, ge=0)
    round_progress: str = ""
    candidate_deliberation: dict[str, CandidateDeliberation] = Field(default_factory=dict)
    attempted_objections: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)
    automatic_revisions: dict[str, int] = Field(default_factory=dict, exclude_if=lambda value: not value)
    round_checks: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    score_roles: list[Role] | None = Field(default=None, exclude_if=lambda value: value is None)
    signoff_roles: list[Role] | None = Field(default=None, exclude_if=lambda value: value is None)
    pending_revisions: dict[str, OptionSeed] = Field(default_factory=dict)
    pending_revision_requests: dict[str, list[str]] = Field(default_factory=dict)
    problem: ProblemFrame | None = None
    problem_round: int = Field(default=0, ge=0)
    problem_views: dict[Role, list[ProblemObservation]] = Field(default_factory=dict)
    problem_ambiguity: dict[Role, str] = Field(default_factory=dict)
    problem_question: dict | None = None
    exploration_dimensions: list[ExplorationDimension] = Field(default_factory=list)
    semantic_relations: list[SemanticRelation] = Field(default_factory=list)
    semantic_history: list[SemanticRelation] = Field(default_factory=list)
    strategy_allocations: list[StrategyAllocation] = Field(default_factory=list)
    divergence_quality: DivergenceQuality | None = None
    supplement_round: int = Field(default=0, ge=0)
    last_supplement_ids: list[str] = Field(default_factory=list)
    score_round: int = Field(default=0, ge=0)
    score_summaries: dict[str, ScoreSummary] = Field(default_factory=dict)
    dominated_by: dict[str, list[str]] = Field(default_factory=dict)
    score_changes: list[ScoreChange] = Field(default_factory=list)
    problem_history: list[ProblemFrame] = Field(default_factory=list)
    objection_history: list[Objection] = Field(default_factory=list)
    # 自主需求入口采用默认假设/默认接受风险时登记在这里，供末端唯一一次确认集中展示。
    deferred_confirmations: list[dict] = Field(default_factory=list, exclude_if=lambda value: not value)
    # 人工引导漏斗的收敛状态（human_funnel 开启时逐轮写入）。
    funnel_state: FunnelState | None = Field(default=None, exclude_if=lambda value: value is None)


class Proposal(Record):
    option_id: str
    sections: dict[str, str]
    dependency_hash: str
    option_version: int | None = Field(default=None, exclude_if=lambda value: value is None)
    revision: int = 0


class DesignQuestion(Record):
    question: Text
    impact: Text
    default: Text
    options: list[ShortText] = Field(default_factory=list, max_length=3)


class DesignProbe(Record):
    questions: list[DesignQuestion] = Field(max_length=2)


class TechnicalReport(Record):
    scope_hash: str = Field(default="", exclude_if=lambda v: not v)
    test_cases: list[VerificationCase] = Field(default_factory=list, exclude_if=lambda v: not v)
    model: ShortText
    sections: dict[str, str]


class ProjectBuild(Record):
    design_fingerprint: str | None = None
    plan_fingerprint: str | None = None
    source_run_id: str
    source_revision: int
    report_hash: str
    source_name: str
    source_report_partial: bool
    directory: str
    verify_locally: bool = False


class ProjectAcceptance(Record):
    persistence_check: dict = Field(default_factory=lambda: {"status": "skipped", "reason": "无写入后查询步骤"})
    test_metrics: dict = Field(default_factory=dict)
    cold_start: dict = Field(default_factory=dict)
    browser_smoke: dict = Field(default_factory=lambda: {"status": "skipped", "reason": "未执行浏览器验收"})
    status: Literal["passed", "failed", "not_run"]
    summary: str
    output: str = ""
    elapsed: float = 0


class ProjectBuildResult(Record):
    files: dict[str, str]
    review_notes: list[str]
    acceptance: ProjectAcceptance | None = None


class DesignReference(Record):
    name: str
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60_000)]


class Blackboard(Record):
    idea: str
    design_reference: DesignReference | None = Field(default=None, exclude_if=lambda value: value is None)
    frame: Frame | None = None
    frame_hints: FrameNotes | None = None
    divergence_notes: dict[Role, str] = Field(default_factory=dict)
    claims: list[Claim] = Field(default_factory=list)
    options: list[Option] = Field(default_factory=list)
    shortlist: list[str] = Field(default_factory=list)
    critiques: dict[Role, Critique] = Field(default_factory=dict)
    objections: list[Objection] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    scores: dict[Role, Scorecard] = Field(default_factory=dict)
    decisions: list[Decision] = Field(default_factory=list)
    proposal: Proposal | None = None
    proposal_review_issues: list[str] = Field(default_factory=list)
    design_questions: list[DesignQuestion] = Field(default_factory=list)
    technical_report: TechnicalReport | None = None
    project_build: ProjectBuild | None = None
    project_questions: list[DesignQuestion] = Field(default_factory=list)
    project_result: ProjectBuildResult | None = None
    signoffs: dict[Role, Signoff] = Field(default_factory=dict)
    review_snapshot_hash: str | None = None
    outcome: Literal["completed", "partial"] | None = None
    stop_reason: str | None = None
    budget_pause: DeliberationPause | None = None
    engineering: Engineering | None = None
    deliberation: Deliberation | None = None

    def design_reference_context(self) -> dict:
        if self.design_reference is None:
            return {}
        return {
            "已有设计规格（供参考）": self.design_reference.model_dump(),
            "规格使用方式": "保留与当前目标一致的内容。如有冲突，以用户明确确认的范围与决定为准。",
        }

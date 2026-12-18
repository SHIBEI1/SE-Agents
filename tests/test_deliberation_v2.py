import pytest
from assignment1 import decision_policy as policy
from assignment1 import funnel, negotiation
from assignment1.argumentation import move_objection
from assignment1.convergence import DeliberationController, update_candidates

from integration.models import prompt_schema
from integration.schemas import (
    Blackboard,
    Claim,
    Decision,
    Deliberation,
    DesignReference,
    Frame,
    Objection,
    Option,
    OptionSeed,
    ProductTradeoff,
    Proposal,
    RunConfig,
    StageBudget,
)
from integration.service import Service


@pytest.fixture
def board():
    option = Option(id="A", title="预约", approach="按时间提交", features=["查询", "预约"],
                    value="减少冲突", limitations="校内", assumptions=[], claim_ids=["C"])
    data = Blackboard(
        idea="多人预约", frame=Frame(audience="学生", goal="减少冲突", constraints="校内"),
        options=[option], shortlist=["A"], claims=[Claim(id="C", author="pm", option_id="A", rationale="需求")],
        deliberation=Deliberation(delegated_decisions=True, frozen_option="A", frozen_version=1),
        proposal=Proposal(option_id="A", dependency_hash="a", sections={"核心功能": "预约", "里程碑": "一周"}),
        objections=[Objection(id="I", option_id="A", author="devil", reason="并发导致重复预约",
                              action="提交时核对", severity="major", kind="technical")],
    )
    negotiation.route_new_objections(data)
    return data


@pytest.mark.parametrize("feature,keep", [
    ("MySQL 还是 PostgreSQL", False), ("使用哪种架构模式", False), ("缓存策略", False),
    ("API协议", False), ("数据库表", False), ("如何实现身份认证", False),
    ("是否支持离线使用", True), ("允许多人同时编辑", True), ("部署到学校内网", True),
])
def test_user_impact(feature, keep):
    item = ProductTradeoff(decision_id="D", feature=feature, title=feature, description=feature,
                           recommended_option="Y", user_impact="用户可用范围", cost_impact="一周",
                           risk_impact="额外验证", recommendation_reason="需求",
                           options=[dict(id="Y", label="需要", disposition="required"),
                                    dict(id="N", label="不需要", disposition="excluded")])
    assert (funnel.product_question(item) is not None) == keep


def test_source_and_reviewer_survive_roundtrip(board):
    issue = Blackboard.model_validate_json(board.model_dump_json()).objections[0]
    assert (issue.category, issue.assigned_to, issue.reviewer) == ("数据一致性", "tech", "devil")
    assert policy.duplicate_issue(board, issue, board.options[0]).id == issue.id
    for update in ({"kind": "value"}, {"basis_ids": ["new"]}, {"reason": "并发导致重复取消"}):
        assert not policy.duplicate_issue(board, issue.model_copy(update=update), board.options[0])


def test_no_unmotivated_reopen(board):
    issue = board.objections[0]
    issue.status = "resolved"
    with pytest.raises(ValueError, match="新证据"):
        move_objection(board, issue, board.options[0], "awaiting_review", "program", "再看一遍")
    assert not negotiation.pending(board)


def test_shared_and_role_dependencies(board):
    option = board.options[0]

    def deps():
        return {r: policy.review_dependencies(board, option, r) for r in ("user", "pm", "tech", "devil")}

    first = deps()
    board.objections[0].reason += "，可复现"
    second = deps()
    assert {r for r in first if first[r] != second[r]} == {"tech", "devil"}
    option.estimated_cost = "十人日"
    assert deps()["user"] == second["user"]
    board.proposal.sections["核心功能"] = "查询"
    assert all(deps()[r] != second[r] for r in first)


def test_local_patch_and_oscillation(board):
    def revise(text):
        ledger = board.deliberation
        ledger.pending_revision_requests = {"A": ["I"]}
        ledger.pending_revisions = {"A": OptionSeed(
            title="改名", approach=text, features=["新功能"], assumptions=[], value="改写", limitations="全部",
        )}
        negotiation.revise_options(board)

    revise("提交前核对")
    assert board.options[0].features == ["查询", "预约"]
    assert board.options[0].title == "预约" and board.options[0].version == 2
    revise("按时间提交")
    assert board.options[0].version == 2 and board.objections[0].revision_count == 1
    board.objections[0].revision_count = 2
    assert not negotiation.pending(board)


def test_stagnation_and_hard_stop(board):
    for _ in range(2):
        update_candidates(board, {"A"})
    assert board.deliberation.candidate_deliberation["A"].stalled_rounds == 2
    board.objections[0].blocking_level = "P0"
    assert DeliberationController(RunConfig()).preflight(board, board.options[0]).pending_ids == ["I"]


def test_ruling_requires_frozen_selection(board):
    selection = Decision(id="D", kind="select", actor="human", reason="仅校内", value={"option_id": "A"},
                         answered_at=1)
    assert policy.adjudicate(board, board.options[0], selection) is None
    board.decisions.append(selection)
    ruling = policy.adjudicate(board, board.options[0], selection)
    assert "并发导致重复预约" in ruling.value["issue_rationales"]["I"]
    assert "D A@v1" in board.objections[0].transitions[-1].rationale


def test_prompt_schema_retains_title_property():
    schema = prompt_schema(OptionSeed.model_json_schema())
    assert "title" in schema["properties"] and "title" in schema["required"]
    assert schema["properties"]["features"]["minItems"] == 1


@pytest.mark.parametrize("idea,attachment", [
    ("想做个工具", None),
    ("学生能查询会议室、预约空闲时段并取消自己的预约，冲突时提示其他时间。", None),
    ("预约会议室", DesignReference(name="要求.md", text="只允许校内预约")),
])
def test_intake_budget_and_resume(tmp_path, idea, attachment):
    service = Service(tmp_path)
    run = service.create(idea, RunConfig(workflow_mode="full", max_calls=60,
                                       stage_budgets={"problem": StageBudget(max_calls=2)}),
                         design_reference=attachment)
    row = service.execute(run)
    assert row["status"] == "partial"
    saved = service.store.board(run)
    assert saved.idea == idea and saved.design_reference == attachment
    metrics = Service(tmp_path).run_metrics(run)
    assert metrics["outcome"] == "BUDGET_EXHAUSTED" and metrics["estimated"]
    assert metrics["totals"]["calls"] == sum(r["calls"] for r in metrics["roles"].values()) == 2
    assert metrics["budget"]["max_calls"] == 60


def test_partial_validation_patch(board):
    option = board.options[0]
    reply = negotiation.RevisionDesign(patch={"validation_plan": "重复预约只成功一次"}, rationale="验收并发")
    patched = negotiation.materialize(option, reply, ["validation_plan"])
    assert patched.validation_plan == "重复预约只成功一次"
    assert patched.features == option.features
    with pytest.raises(ValueError, match="editable_fields"):
        negotiation.materialize(option, reply, ["features"])


def test_patch_reopens_only_related_closed_issues(board):
    first = board.objections[0]
    first.status = "resolved"
    second = first.model_copy(update={"id": "J", "affected_sections": ["validation_plan"]}, deep=True)
    board.objections.append(second)
    option = board.options[0]
    seed = negotiation.patched_option(option, {"implementation_path": ["检查并发写入"]})
    negotiation.apply_revision(board, option, seed, "改动实现路径", [])
    assert first.status == "awaiting_review"
    assert "implementation_path" in first.transitions[-1].rationale
    assert second.status == "resolved" and second.option_version == 2


def test_excluded_feature_and_frozen_spec_after_resume(tmp_path):
    from test_funnel_contract import answer, start, to_scope

    service, run = start(tmp_path)
    to_scope(service, run)
    before = service.store.call_log(run)
    service = Service(tmp_path)
    answer(service, run, choice="accept")
    after = service.store.call_log(run)
    assert before == after[:len(before)]
    assert not any(c["task"].split(":")[0] in {"critique", "diverge", "scope_refine"}
                   for c in after[len(before):])
    saved = service.store.board(run)
    with pytest.raises(ValueError, match="非首版"):
        funnel.validate_text(saved, [("核心功能", "首版用户可自动预约")])
    spec = saved.engineering.design.model_copy(update={"title": "未确认方向"})
    with pytest.raises(ValueError):
        funnel.validate_spec(saved, spec)
    assert service.run_metrics(run)["human_decisions"] >= 3


def test_atomic_final_reserve(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from integration.storage import BudgetLimit

    service = Service(tmp_path)
    run = service.create("预约", RunConfig(workflow_mode="full", human_funnel=True, max_tokens=1000))
    config = service.config(run)
    service.store.begin(run)

    def attempt(i):
        try:
            service.store.reserve(run, f"signoff:tech:{i}", "tech", str(i), str(i), 400, config)
        except BudgetLimit:
            return False
        return True

    with ThreadPoolExecutor(3) as pool:
        assert sum(pool.map(attempt, range(3))) == 1
    service.store.reserve(run, "requirements_spec:pm:1", "pm", "req", "req", 600, config)


def test_budget_does_not_close_hard_issue(tmp_path, board):
    from integration.schemas import DeliberationPause

    service = Service(tmp_path)
    board.objections[0].blocking_level = "P0"
    run = service.store.create(board, RunConfig(workflow_mode="full"))
    service.store.begin(run)
    board.budget_pause = DeliberationPause(kind="tokens")
    service.store.publish(run, 0, "budget", board, finish_partial=True)
    assert service.run_metrics(run)["outcome"] == "BUDGET_EXHAUSTED"
    assert service.store.board(run).objections[0].status == "open"

def test_identical_directions_retain_authors(board):
    from assignment1.semantic import merge_identical

    for i, role in enumerate(["devil", "tech", "user"]):
        board.claims.append(Claim(id=f"C{i}", author=role, option_id=f"B{i}", rationale="用户原文"))
        board.options.append(board.options[0].model_copy(update={
            "id": f"B{i}", "claim_ids": [f"C{i}"], "features": ["预约", "查询"],
        }, deep=True))
    merge_identical(board)
    assert [o.id for o in board.options if o.status == "active"] == ["A"]
    assert set(board.options[0].claim_ids) == {"C", "C0", "C1", "C2"}


def test_duplicate_reports_keep_evidence_without_new_round(board):
    from assignment1.deliberation import record_objections

    from integration.schemas import ROLES, Critique, ObjectionSeed

    issue = board.objections[0]
    issue.status = "resolved"
    issue.basis_ids = ["C"]
    seed = ObjectionSeed.model_validate(issue.model_dump(include=set(ObjectionSeed.model_fields)))
    critiques = {r: Critique(reviews=[], objections=[seed]) for r in ROLES}
    record_objections(board, {}, critiques=critiques)
    assert len(board.objections) == 1 and not negotiation.pending(board)
    assert {r["role"] for r in issue.reports} == set(ROLES)
    assert all(r["report"]["basis_ids"] == ["C"] for r in issue.reports)

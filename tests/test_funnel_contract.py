from pathlib import Path

import pytest
from assignment1 import funnel, phases, trade_study
from assignment1.chat import chat_answer, question_text
from assignment1.convergence import DeliberationController, get_eligible_candidates

from integration import models
from integration.mock import mock_reply
from integration.schemas import DesignReference, Objection, RunConfig, StageBudget
from integration.service import Service

IDEA = "查找校园开放自习空间，减少白跑"


def start(tmp_path, **kw):
    service = Service(tmp_path)
    config = RunConfig(workflow_mode="full", human_funnel=True, **kw)
    run = service.create(IDEA, config)
    service.execute(run)
    return service, run


def answer(s, run, **value):
    req = s.request(run)
    return s.execute(run, {"request_id": req["id"], "value": value, "reason": "用户指定测试范围"})


def shortlist(s, run, size=2):
    req = s.request(run)
    assert req["kind"] == "funnel_directions"
    p = req["payload"]
    assert 6 <= len(p["options"]) <= 8
    assert "AI 推荐" in question_text(req)
    picks = p["recommended_ids"][:size]
    if size == 3:
        picks.append(next(x["id"] for x in p["options"] if x["id"] not in picks))
    answer(s, run, option_ids=picks, preferences="降低成本", excluded_features=["自动预约"])
    return picks


def to_scope(s, run):
    picks = shortlist(s, run)
    req = s.request(run)
    assert req["kind"] == "select"
    p = req["payload"]
    assert set(picks) == {x["option_id"] for x in p["rankings"]}
    answer(s, run, option_id=p["recommended_id"])
    assert s.request(run)["kind"] == "funnel_tradeoff"


def test_real_snapshots_resume_non_top_and_handoff(tmp_path, monkeypatch):
    observed = []

    def provider(task, role, payload):
        observed.append((task, payload))
        return mock_reply(task, role, payload)

    monkeypatch.setattr(models, "mock_reply", provider)
    s, run = start(tmp_path)
    picks = shortlist(s, run, 3)
    s = Service(tmp_path)
    req = s.request(run)
    assert req["kind"] == "select"
    assert "已解决" in question_text(req)
    f = funnel.state(s.store.board(run))
    gone = f.eliminated_candidates[0]
    with pytest.raises(ValueError):
        answer(s, run, option_id=gone)
    rows = req["payload"]["rankings"]
    winner = next(
        x["option_id"] for x in rows if x["option_id"] != req["payload"]["recommended_id"]
    )
    answer(s, run, option_id=winner)
    req = s.request(run)
    assert req["kind"] == "funnel_tradeoff"
    assert req["payload"]["alternatives"]
    trade = req["payload"]["tradeoffs"][0]
    assert trade["options"][1]["label"] in question_text(req)
    assert trade["recommendation_reason"] in question_text(req)
    with pytest.raises(ValueError):
        answer(s, run, choice="accept", choices={"bad": "X"})
    with pytest.raises(ValueError):
        answer(s, run, choice="accept", required_features=["自动预约"])
    with pytest.raises(ValueError):
        answer(s, run, choice="accept", excluded_features=["记录"], deferred_features=["记录"])
    parsed = chat_answer(req, "D1=B；增加 收藏；延期 导航；排除 评论；优先移动端", [], None)
    row = Service(tmp_path).execute(run, parsed)
    assert row["stage"] == "plan_confirm", row
    board = s.store.board(run)
    f = funnel.state(board)
    assert f.required_features[-1] == "收藏" and trade["feature"] in f.required_features
    assert f.excluded_features == ["自动预约", "评论"] and f.deferred_features == ["导航"]
    assert "优先移动端" in f.user_preferences
    assert len(f.stage_snapshots) == 3
    before = set(f.initial_candidates)
    for snap in f.stage_snapshots:
        assert set(snap.active_candidates) <= before
        before = set(snap.active_candidates)
        assert snap.timestamp > 0 and snap.decision_ref in {d.id for d in board.decisions}
        assert snap.versions[winner] == 1
    assert f.stage_snapshots[0].active_candidates == picks
    assert f.stage_snapshots[1].active_candidates == board.shortlist == [winner]
    assert f.direction_frozen and f.scope_frozen and not f.allow_new_candidates
    assert set(f.eliminated_candidates) == set(f.initial_candidates) - {winner}
    assert board.deliberation.frozen_option == winner
    for task, payload in observed:
        if task in {"critique", "score", "score_feedback"}:
            assert {x["id"] for x in payload["options"]} <= set(picks)
        if task in {"scope_refine", "signoff", "engineering_design", "task_decompose"}:
            assert payload["funnel"]["active_candidates"] == [winner]
    assert sum(t == "scope_refine" for t, _ in observed) == 1
    assert not any(t in {"synthesize", "supplement_divergence"} for t, _ in observed)
    spec = board.engineering.design
    assert set(f.decision_refs) <= set(spec.decision_context.decision_ids)
    assert {x.description for x in spec.requirements} == set(f.required_features)
    assert {ref for t in board.engineering.plan.tasks for ref in t.requirement_ids} == {
        x.id for x in spec.requirements
    }
    row = answer(s, run, approve=True, snapshot=s.request(run)["payload"]["snapshot"])
    assert row["status"] == "completed" and s.store.board(run).engineering.schedule_rows


def test_single_skip_guards_and_grounded_change(tmp_path):
    s, run = start(tmp_path)
    picks = shortlist(s, run, 1)
    req = s.request(run)
    assert req["kind"] == "funnel_tradeoff"
    board = s.store.board(run)
    assert board.deliberation.frozen_option == picks[0]
    assert any(
        "feasibility" in x["task"] or x["task"].startswith("critique:")
        for x in s.store.call_log(run)
    )
    with pytest.raises(ValueError):
        phases.synthesize(board, None)
    option = get_eligible_candidates(board)[picks[0]]
    option.approach = "首版不支持在线预约自习座位"
    old = trade_study.role_scores(board, option)["pm"].model_copy(deep=True)
    new = old.model_copy(deep=True)
    new.scores.value = 3
    batch = trade_study.ReassessmentBatch(
        options=[
            {
                "assessment": new,
                "reason": "依据产品边界调整",
                "source_id": option.id,
                "original_quote": "首版支持在线预约自习座位",
                "interpretation": "非查询功能暂缓",
            }
        ]
    )
    for quote, source, version in [
        ("首版支持在线预约自习座位", option.id, 1),
        (option.approach, "other", 1),
        (option.approach, option.id, 2),
    ]:
        row = batch.options[0]
        row.original_quote, row.source_id, row.source_version = quote, source, version
        with pytest.raises(ValueError):
            trade_study.record_reassessment(board, "pm", [option], batch)
        assert trade_study.role_scores(board, option)["pm"] == old
    row.source_version = 1
    trade_study.record_reassessment(board, "pm", [option], batch)
    assert board.deliberation.score_changes[-1].interpretation == "非查询功能暂缓"
    board.objections.append(
        Objection(
            id="OBJ-900",
            author="tech",
            option_id=picks[0],
            kind="technical",
            severity="major",
            reason="约束冲突",
            action="停止",
            blocking_level="P0",
        )
    )
    assert not get_eligible_candidates(board)
    assert DeliberationController(s.config(run)).recommend(board) is None
    board.shortlist.append(funnel.state(board).eliminated_candidates[0])
    with pytest.raises(ValueError):
        funnel.guard(board)


def test_no_choices_and_all_unviable(tmp_path, monkeypatch):
    def provider(task, role, payload):
        result = mock_reply(task, role, payload)
        if task == "scope_refine":
            result["tradeoffs"][0]["title"] = "使用什么数据库"
        if task == "diverge" and empty:
            result["options"] = []
        return result

    monkeypatch.setattr(models, "mock_reply", provider)
    empty = False
    s, run = start(tmp_path)
    shortlist(s, run, 1)
    assert s.request(run)["kind"] == "plan_confirm"
    assert funnel.state(s.store.board(run)).scope_frozen
    empty = True
    s, run = start(tmp_path)
    assert s.store.run(run)["status"] == "partial" and not s.request(run)
    assert "无可行" in s.store.board(run).stop_reason


@pytest.mark.parametrize("defect", ["missing", "excluded", "deferred", "unknown", "limit"])
def test_spec_repair_or_stop(tmp_path, monkeypatch, defect):
    def provider(task, role, payload):
        result = mock_reply(task, role, payload)
        if task == "requirements_spec" and defect in {"missing", "limit"}:
            result["requirements"].pop()
        if task == "engineering_design" and defect in {"excluded", "deferred", "unknown"}:
            if defect == "unknown":
                result["decision_context"]["option_id"] = "OPT-999"
            else:
                bad = payload["funnel"][defect + "_features"][0]
                result["modules"][0]["responsibility"] = "新增" + bad
        return result

    monkeypatch.setattr(models, "mock_reply", provider)
    s, run = start(tmp_path, max_scope_repairs=0 if defect == "limit" else 1)
    to_scope(s, run)
    row = answer(s, run, choice="accept")
    board = s.store.board(run)
    if defect in {"missing", "excluded", "deferred"}:
        assert row["stage"] == "plan_confirm"
        funnel.validate_spec(board, board.engineering.design)
        assert funnel.state(board).repairs
    else:
        assert row["status"] == "partial" and "冻结范围" in board.stop_reason
        assert (board.engineering.requirements or funnel.state(board).pending_draft) and not board.engineering.plan
    assert sum(x["task"].startswith("diverge:") for x in s.store.call_log(run)) == 4


def test_controlled_reopen(tmp_path):
    s, run = start(tmp_path, max_calls=100, max_tokens=500000)
    to_scope(s, run)
    row = answer(s, run, choice="accept")
    board = s.store.board(run)
    before = funnel.features(funnel.state(board))
    change = {
        "target": "required_features",
        "name": before["deferred_features"][0],
        "cause": "user_change",
        "evidence": "用户要求本期上线反馈入口",
    }
    with pytest.raises(ValueError):
        s.execute(run, reopen={**change, "cause": "low_score", "revision": row["revision"]})
    for approve in (False, True):
        row = s.execute(run, reopen={**change, "revision": row["revision"]})
        assert s.request(run)["kind"] == "funnel_reopen"
        assert funnel.features(funnel.state(s.store.board(run))) == before
        row = answer(s, run, approve=approve)
        assert row["stage"] == "plan_confirm", row
        f = funnel.state(s.store.board(run))
        assert f.scope_frozen and f.reopen_history[-1]["approved"] == approve
        if not approve:
            assert funnel.features(f) == before
        else:
            assert f.baseline.version == funnel.state(board).baseline.version + 1
            assert f.baseline.scope_hash != funnel.state(board).baseline.scope_hash
            updated = s.store.board(run).engineering
            assert updated.requirements_approval != board.engineering.requirements_approval
            assert updated.design_approval != board.engineering.design_approval
            assert updated.plan.scope_hash == f.baseline.scope_hash
            assert f.required_features == before["required_features"] + [change["name"]]
            assert f.excluded_features == before["excluded_features"]
            assert f.active_candidates == board.shortlist
    with pytest.raises(ValueError):
        s.execute(
            run, reopen={**change, "revision": row["revision"], "target": "deferred_features"}
        )


def test_resume_budget_exhausted_and_upload_skip(tmp_path):
    s, run = start(tmp_path, stage_budgets={"negotiation": StageBudget(max_calls=1)})
    shortlist(s, run)
    row = s.store.run(run)
    assert row["status"] == "partial" and s.store.board(run).deliberation.pause
    previous = s.store.call_log(run)
    s = Service(tmp_path)
    s.execute(run, budget_revision=row["revision"], resume_limit=20)
    assert s.request(run)["kind"] == "select"
    log = s.store.call_log(run)
    assert log[: len(previous)] == previous
    assert sum(x["task"].startswith("diverge:") for x in log) == 4
    run = s.create(
        "",
        RunConfig(workflow_mode="full", human_funnel=True),
        design_reference=DesignReference(name="spec.md", text="已有完整设计规格"),
    )
    assert s.config(run).workflow_mode == "planning"
    assert s.store.board(run).deliberation is None and not s.config(run).human_funnel
    assert not RunConfig(workflow_mode="full", human_funnel=True, evaluation_only=True).uses_funnel


def test_workbench_three_forms(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("SE_AGENTS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(models, "configured_model", lambda: RunConfig(mode="deepseek"))
    original = models.ModelRunner.__init__

    def mock_init(self, store, run_id, config, **kwargs):
        original(self, store, run_id, config.model_copy(update={"mode": "mock"}), **kwargs)

    monkeypatch.setattr(models.ModelRunner, "__init__", mock_init)
    app = AppTest.from_file(
        str(Path(__file__).parents[1] / "integration/app.py"), default_timeout=45
    ).run()
    assert app.checkbox(key="human-funnel").value
    app.chat_input(key="new_idea").set_value(IDEA).run()
    assert "work" not in app.session_state
    next(b for b in app.button if b.label == "确认用量并启动").click().run()
    s = Service(tmp_path)
    for kind in ("funnel_directions", "select", "funnel_tradeoff", "plan_confirm"):
        # Streamlit may already have collected a fast mock future on rerun.
        if "work" in app.session_state:
            app.session_state["work"].result(timeout=45)
        app.run()
        assert not app.exception
        run = s.store.list_runs()[0]["id"]
        assert s.request(run)["kind"] == kind
        if kind != "plan_confirm":
            next(b for b in app.button if b.label == "采纳全部推荐").click().run()
    assert s.store.board(run).engineering.plan


def test_explicit_direction_reopen_and_legacy_read(tmp_path):
    from integration.schemas import FunnelState

    s, run = start(tmp_path, max_calls=100, max_tokens=500000)
    to_scope(s, run)
    row = answer(s, run, choice="accept")
    old = s.store.board(run)
    prior = funnel.state(old)
    alternative = next(iter(funnel.reopen_targets(old)))
    request = dict(
        revision=row["revision"],
        cause="user_change",
        evidence="用户要求改用离线速查",
        name=alternative,
        target="direction",
    )
    s.execute(run, reopen=request)
    assert s.request(run)["kind"] == "funnel_reopen"
    row = answer(s, run, approve=True)
    assert row["stage"] == "plan_confirm", row
    new = s.store.board(run)
    assert new.shortlist == [alternative] and funnel.features(funnel.state(new)) == funnel.features(
        prior
    )
    assert new.engineering.design.decision_context.option_id == alternative
    assert sum(x["task"].startswith("diverge:") for x in s.store.call_log(run)) == 4
    legacy = FunnelState.model_validate(
        {
            "round": 2,
            "active_candidates": old.shortlist,
            "locked_decisions": ["原选择"],
            "decision_refs": prior.decision_refs[:2],
        }
    )
    old.deliberation.funnel_state = legacy
    funnel.upgrade(old)
    funnel.guard(old)
    assert legacy.direction_frozen and not legacy.scope_frozen


def test_blocked_and_nonrecommended_eligibility(tmp_path):
    s, run = start(tmp_path)
    picks = shortlist(s, run, 3)
    board = s.store.board(run)
    assert len(get_eligible_candidates(board)) == 3
    board.objections.append(
        Objection(
            id="OBJ-999",
            author="tech",
            option_id=picks[0],
            kind="resource",
            severity="major",
            reason="资源不可用",
            action="停止",
            blocking_level="P0",
        )
    )
    assert set(get_eligible_candidates(board)) == set(picks[1:])
    assert DeliberationController(s.config(run)).recommend(board).id in picks[1:]
    metrics = s.store.stage_metrics(run)
    assert sum(x["calls"] for x in metrics.values()) == len(s.store.call_log(run))
    assert all(x["input_tokens"] + x["output_tokens"] == x["tokens"] for x in metrics.values())


def test_all_fail_hard_constraints_and_scope_rebind(tmp_path):
    from integration.schemas import ConstraintCheck

    s, run = start(tmp_path)
    to_scope(s, run)
    answer(s, run, choice="accept")
    board = s.store.board(run)
    spec = board.engineering.design.model_copy(deep=True)
    old = spec.requirements[0].id
    spec.requirements[0].id = "R01"
    spec.modules[0].requirement_ids[0] = "R01"
    fixed = funnel.local_repair(board, spec, 1, "engineering_design")
    assert fixed.requirements[0].id == old and fixed.modules[0].requirement_ids[0] == old
    funnel.validate_spec(board, fixed)
    for item in board.options:
        item.hard_constraint_results = [
            ConstraintCheck(
                constraint_id="HC-1", result="FAIL", rationale="违反数据限制", basis="design"
            )
        ]
    assert get_eligible_candidates(board) == {}
    with pytest.raises(ValueError, match="硬阻塞"):
        funnel.validate_spec(board, fixed)

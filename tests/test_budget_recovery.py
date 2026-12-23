import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import httpx
import pytest
from openai import APIConnectionError, APIStatusError
from test_engineering import approve, design, plan

from integration.cli import describe
from integration.models import ModelError, ModelRunner
from integration.schemas import DeliberationPause, Frame, RunConfig, StageBudget
from integration.service import Service
from integration.storage import BudgetLimit


@pytest.mark.parametrize(("rejected", "expected", "tokens"), [(True, "rejected", 0), (False, "unknown", None)])
def test_explicit_rejection_and_uncertain_usage_are_accounted_differently(tmp_path, rejected, expected, tokens):
    service = Service(tmp_path)
    config = RunConfig(max_calls=1)
    run = service.create("测试模型请求结算", config)
    service.store.begin(run)
    runner = ModelRunner(service.store, run, config)
    request = httpx.Request("POST", "https://example.invalid/chat/completions")

    def provider(**kwargs):
        if rejected:
            raise APIStatusError("拒绝", response=httpx.Response(400, request=request), body=None)
        raise APIConnectionError(request=request)

    runner.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=provider)))
    with pytest.raises((ModelError, BudgetLimit)):
        runner.run("chat_frame", "pm", {}, Frame)
    call, = service.store.call_log(run)
    assert (call["status"], call["tokens"]) == (expected, tokens)
    with service.store.connect() as db:
        reserved = db.execute("SELECT reserved FROM calls WHERE run_id=?", (run,)).fetchone()["reserved"]
    assert service.store.stage_token_usage(run, "problem") == (0 if rejected else reserved)


def test_concurrent_reservations_share_one_token_limit(tmp_path):
    service = Service(tmp_path)
    config = RunConfig(max_tokens=100)
    run = service.create("并发预算", config)
    service.store.begin(run)
    start = Barrier(3)

    def reserve(index):
        start.wait(timeout=10)
        try:
            service.store.reserve(run, f"respond:pm:{index}", "pm", str(index), str(index), 60, config)
        except BudgetLimit:
            return False
        return True

    with ThreadPoolExecutor(3) as pool:
        assert sum(pool.map(reserve, range(3))) == 1
    assert service.store.call_log(run)[0]["status"] == "pending"


def test_recovery_after_cache_insert_fault_does_not_repeat_provider_call(tmp_path, monkeypatch):
    calls = []

    def provider(phase, role, payload):
        assert phase == "engineering_design"
        calls.append(phase)
        return design("故障恢复的设计")

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run = service.create("导入设计规格并拆分任务", RunConfig(workflow_mode="planning"))
    with service.store.connect(write=True) as db:
        db.execute("""CREATE TRIGGER interrupt_cache BEFORE INSERT ON task_results
                      BEGIN SELECT RAISE(ABORT, 'fault after settlement'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="fault after settlement"):
        service.execute(run)
    pending, = service.store.call_log(run)
    assert pending["status"] == "pending" and pending["tokens"] is None
    with service.store.connect(write=True) as db:
        db.execute("DROP TRIGGER interrupt_cache")
    restarted = Service(tmp_path)
    assert restarted.execute(run)["status"] == "waiting_input"
    assert restarted.request(run)["kind"] == "design_confirm"
    accounted, = restarted.store.call_log(run)
    assert accounted["status"] == "ok" and accounted["tokens"] > 0
    assert calls == ["engineering_design"]


def test_planning_resumes_from_same_checkpoint_after_raising_call_limit(tmp_path, monkeypatch):
    phases = []

    def provider(phase, role, payload):
        phases.append(phase)
        return {"engineering_design": design, "task_decompose": plan,
                "plan_review": lambda: {"findings": []}}[phase]()

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run = service.create("生成任务计划", RunConfig(workflow_mode="planning", max_calls=1))
    assert service.execute(run)["status"] == "waiting_input"
    stopped = approve(service, run)
    assert stopped["status"] == "partial" and stopped["stage"] == "task_decompose"
    board = service.store.board(run)
    assert board.deliberation is None
    assert describe(service, run)["pause"]["kind"] == "calls"
    calls = service.store.call_log(run)
    restarted = Service(tmp_path)
    with pytest.raises(ValueError, match="提高触发停机"):
        restarted.execute(run, budget_revision=stopped["revision"])
    row = restarted.execute(run, budget_revision=stopped["revision"], resume_limit=5)
    assert row["status"] == "waiting_input"
    assert restarted.request(run)["kind"] == "plan_confirm"
    assert restarted.store.board(run, stopped["revision"]) == board
    assert restarted.store.call_log(run)[:len(calls)] == calls
    assert phases == ["engineering_design", "task_decompose", "plan_review"]


def test_automatic_budget_resume_preserves_checkpoint_and_approval(tmp_path, monkeypatch):
    phases = []

    def provider(phase, role, payload):
        phases.append(phase)
        return {"engineering_design": design, "task_decompose": plan,
                "plan_review": lambda: {"findings": []}}[phase]()

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run = service.create("生成任务计划", RunConfig(
        workflow_mode="planning", max_calls=1, auto_expand_budget=True,
    ))
    assert service.execute(run)["status"] == "waiting_input"
    result = approve(service, run)
    assert result["status"] == "waiting_input"
    assert service.request(run)["kind"] == "plan_confirm"
    assert service.config(run).max_calls == 9
    assert phases == ["engineering_design", "task_decompose", "plan_review"]
    assert service.store.board(run).engineering.plan_approval is None


def test_automatic_phase_budget_resumes_calls_and_tokens(tmp_path):
    from assignment1.benchmark import CASES

    service = Service(tmp_path)
    case = CASES["study"]
    run = service.create(case.idea, RunConfig(
        workflow_mode="full", max_calls=100, max_tokens=800_000, auto_expand_budget=True,
        stage_budgets={"negotiation": StageBudget(max_calls=1, max_tokens=1)},
    ), case.frame)
    result = service.execute(run)
    assert result["status"] == "waiting_input", result["error"]
    assert service.request(run)["kind"] == "proposal_confirm"
    config = service.config(run)
    assert config.stage_budgets["negotiation"].max_tokens > 1
    assert config.stage_budgets["negotiation"].max_calls > 1
    assert service.store.call_log(run)


@pytest.mark.parametrize("limit", [8, 200])
def test_phase_automatic_growth_respects_task_limit(tmp_path, limit):
    service = Service(tmp_path)
    run = service.create("额度恢复", RunConfig(
        max_calls=limit, stage_budgets={"negotiation": StageBudget(max_calls=limit)},
    ))
    service.store.finish(run, "partial")
    row = service.store.run(run)
    options = service.automatic_budget_options(
        row, DeliberationPause(kind="calls", phase="negotiation"), service.config(run),
    )
    if limit == 200:
        assert options == {}
        assert service.config(run).max_calls == 200
    else:
        assert service.config(run).max_calls == 16
        assert options == {"budget_revision": row["revision"], "resume_limit": 16}


def test_automatic_budget_recovery_stops_when_no_requests_are_made(tmp_path, monkeypatch):
    service = Service(tmp_path)
    run = service.create("没有进展", RunConfig(max_calls=48, auto_expand_budget=True))
    board = service.store.board(run)
    board.budget_pause = DeliberationPause(kind="calls")
    board.outcome = "partial"
    service.store.publish(run, 0, "budget", board, finish_partial=True)
    calls = []

    def stuck(*args, **kwargs):
        calls.append(kwargs)
        return service.store.run(run)

    monkeypatch.setattr(service, "_execute_once", stuck)
    assert service.execute(run)["status"] == "partial"
    assert len(calls) == 4
    assert "停止重试以避免空转" in service.store.activities(run)[-1]["detail"]


def test_sqlite_history_from_recommendation_trial_remains_readable(tmp_path):
    service = Service(tmp_path)
    run = service.create("历史推荐记录", RunConfig(workflow_mode="full"), Frame(
        audience="学生", goal="查找教室", constraints="使用公开信息",
    ))
    board = service.store.board(run).model_dump()
    config = service.config(run).model_dump()
    config.update(
        recommendation_trial=True, phase_models={"negotiation": "模型一"}, task_models={"score": "模型二"},
    )
    config["stage_budgets"]["recommendation"] = {"max_tokens": 40000}
    board["deliberation"].update(
        attempted_objections={"OBJ-001": "fingerprint"},
        automatic_revisions={"OPT-001": 1}, round_checks=["HC-01"],
        score_roles=["tech", "devil"], signoff_roles=["tech"],
        pause={"kind": "tokens", "phase": "recommendation"},
        convergence={"status": "BUDGET_EXHAUSTED", "reason": "预算用完", "pending_ids": ["OBJ-001"]},
    )
    board["objections"] = [{"id": "OBJ-001", "option_id": "OPT-001", "author": "devil",
                            "kind": "technical", "severity": "major", "reason": "缺少批次校验",
                            "action": "复核批次", "contributors": ["tech"]}]
    with service.store.connect(write=True) as db:
        db.execute("UPDATE runs SET status='partial', config=? WHERE id=?", (json.dumps(config), run))
        db.execute("UPDATE revisions SET board=? WHERE run_id=?", (json.dumps(board), run))
    restarted = Service(tmp_path)
    assert restarted.config(run).phase_models == {"negotiation": "模型一"}
    restored = restarted.store.board(run)
    assert restored.objections[0].contributors == ["tech"]
    assert restored.deliberation.automatic_revisions == {"OPT-001": 1}
    assert describe(restarted, run)["pause"]["current_limit"] == 40000
    assert restarted.store.stage_token_usage(run, "recommendation") == 0


def test_automatic_budget_does_not_treat_network_failures_as_progress(tmp_path, monkeypatch):
    service = Service(tmp_path)
    run = service.create("接口异常不自动烧预算", RunConfig(max_tokens=160_000, auto_expand_budget=True))
    board = service.store.board(run)
    board.budget_pause = DeliberationPause(kind="tokens")
    board.outcome = "partial"
    service.store.publish(run, 0, "budget", board, finish_partial=True)
    monkeypatch.setattr(service.store, "call_log", lambda _: [
        {"status": "unknown", "diagnostic": "连接错误"} for _ in range(3)
    ])
    resumed = []

    def unavailable(*args, **kwargs):
        resumed.append(kwargs)
        return service.store.run(run)

    monkeypatch.setattr(service, "_execute_once", unavailable)
    row = service.execute(run, chat=None)
    assert row["status"] == "partial" and len(resumed) == 1
    assert "模型接口连续连接失败" in service.store.board(run).stop_reason
    assert service.config(run).max_tokens == 160_000


@pytest.mark.parametrize("limits", [{"build_max_calls": 1}, {"build_max_tokens": 100}])
def test_independent_build_limits(tmp_path, limits):
    from integration.budgets import FULL_BUDGET

    service = Service(tmp_path)
    config = RunConfig(**FULL_BUDGET, **limits)
    run = service.create("独立构建预算", config)
    service.store.begin(run)
    reserve = service.store.reserve
    reserve(run, "report_delivery:tech", "tech", "a", "a", config.max_tokens - 1, config)
    reserve(run, "project_plan", "tech", "b", "b", 100, config)
    with pytest.raises(BudgetLimit):
        reserve(run, "project_file:tech", "tech", "c", "c", 1, config)
    reserve(run, "report_delivery:tech", "tech", "d", "d", 1, config)


def test_specification_reservations_from_meeting_room_run(tmp_path):
    from integration.budgets import FULL_BUDGET, default_stage_budgets

    service = Service(tmp_path)
    config = RunConfig(**FULL_BUDGET, stage_budgets=default_stage_budgets())
    run = service.create("会议室预约规格阶段", config)
    service.store.begin(run)
    for task, reserved, actual in [
        ("report_delivery", 106266, 106266),  # 已结算的报告与需求调用合计
        ("engineering_design", 74008, 29166),
        ("report_recheck", 26846, 6679),
    ]:
        call, _ = service.store.reserve(run, task + ":tech", "tech", task, task, reserved, config)
        service.store.end_call(call, "ok", {"total_tokens": actual}, 1)
    assert service.store.stage_token_usage(run, "specification") == 142111
    with pytest.raises(BudgetLimit, match="规格生成阶段"):
        service.store.reserve(run, "engineering_design:tech", "tech", "x", "x", 74008, config)


@pytest.mark.parametrize("explicit", [True, False])
def test_specification_can_use_unspent_budget_only_by_default(tmp_path, explicit):
    from integration.budgets import FULL_BUDGET

    service = Service(tmp_path)
    custom = {"specification": StageBudget(max_tokens=190000)} if explicit else {}
    run = service.create("会议室预约", RunConfig(workflow_mode="full", **FULL_BUDGET, stage_budgets=custom))
    config = service.config(run)
    service.store.begin(run)

    def reserve(task, tokens):
        return service.store.reserve(run, task + ":tech", "tech", task, task, tokens, config)

    reserve("prior", 175000)
    reserve("report_delivery", 125000)
    if explicit:
        with pytest.raises(BudgetLimit, match="规格生成阶段"):
            reserve("engineering_design", 80000)
        return
    reserve("engineering_design", 80000)
    reserve("report_recheck", 220000)
    reserve("task_decompose", 200000)
    with pytest.raises(BudgetLimit):
        reserve("plan_review", 1)


@pytest.mark.parametrize("kind", ["tokens", "calls"])
def test_build_resume_extends_only_the_charged_pool(tmp_path, kind):
    service = Service(tmp_path)
    config = RunConfig(build_max_tokens=100, build_max_calls=1)
    run = service.create("构建重试", config)
    service.store.begin(run)
    reserve = service.store.reserve
    reserve(run, "project_probe:tech", "tech", "a", "a", 100, config)
    with pytest.raises(BudgetLimit):
        reserve(run, "project_file:tech", "tech", "b", "b", 1, config)
    board = SimpleNamespace(project_build=True, budget_pause=DeliberationPause(kind=kind))
    pause = service.resumable_pause({"status": "partial"}, board, config)
    old, _ = service.resume_bounds(pause, config)
    assert old == (100 if kind == "tokens" else 1)
    assert not service.automatic_budget_options({}, pause, config)
    updated, _ = service.extend_budget(pause, config, old + 1)
    assert getattr(updated, "build_max_" + kind) == old + 1
    assert (updated.max_calls, updated.max_tokens) == (config.max_calls, config.max_tokens)


def test_new_runs_have_no_default_cumulative_or_stage_ceiling(tmp_path):
    service = Service(tmp_path)
    run = service.create("新任务", RunConfig(workflow_mode="full"))
    cfg = service.config(run)
    assert cfg.max_calls is cfg.max_tokens is cfg.max_seconds is None
    assert cfg.build_max_calls is cfg.build_max_tokens is None
    assert not cfg.stage_budgets
    service.store.begin(run)
    with service.store.connect(write=True) as db:
        db.execute("UPDATE runs SET elapsed=7200 WHERE id=?", (run,))
    reserve = service.store.reserve
    for task in ("engineering_design", "project_file"):
        reserve(run, task + ":tech", "tech", task, task, 2_000_000, cfg)


def test_optional_spending_limit_uses_lower_ceiling_and_requires_price():
    from integration.budgets import optional_limits

    assert optional_limits(0, 0, 0)["max_tokens"] is None
    assert optional_limits(0, 3, 1)["max_tokens"] == 333333
    assert optional_limits(900, 3, 1)["max_tokens"] == 900
    with pytest.raises(ValueError):
        optional_limits(0, 0, 3)


def test_pre_upgrade_null_build_limits_keep_old_ceiling(tmp_path):
    from integration.budgets import BUILD_BUDGET

    service = Service(tmp_path)
    run = service.create("旧版", RunConfig(max_tokens=800_000))
    raw = json.loads(service.store.run(run)["config"])
    raw.pop("budget_version")
    raw.pop("token_price_per_million")
    with service.store.connect(write=True) as db:
        db.execute("UPDATE runs SET config=? WHERE id=?", (json.dumps(raw), run))
    old = service.config(run)
    assert old.build_max_tokens == BUILD_BUDGET["max_tokens"]
    assert old.build_max_calls == BUILD_BUDGET["max_calls"]
    assert old.max_tokens == 800_000


def test_price_estimate_and_explicit_token_limit_survive_reload(tmp_path):
    from integration.budgets import optional_limits

    service = Service(tmp_path)
    run = service.create("估算", RunConfig(**optional_limits(0, 10, 1)))
    service.store.begin(run)
    cfg = service.config(run)
    call, _ = service.store.reserve(run, "demo:tech", "tech", "a", "a", 80000, cfg)
    service.store.end_call(call, "ok", {"total_tokens": 70000}, 1)
    with pytest.raises(BudgetLimit):
        service.store.reserve(run, "next:tech", "tech", "b", "b", 30001, cfg)
    assert service.run_metrics(run)["estimated_cost_cny"] == pytest.approx(0.7)

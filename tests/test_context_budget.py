from types import SimpleNamespace as NS

import pytest

from integration.context_budget import (
    ContextBudgetExceeded,
    compact_board_context,
    estimate_tokens,
    prepare_input,
)
from integration.models import ModelRunner
from integration.schemas import Frame, RunConfig
from integration.service import Service


def test_projection_preserves_working_set():
    option = dict(id="A", version=2, features=["核查"], approach="逐条核对")
    issue = dict(id="I", option_id="A", option_version=1, reason="不得超过 3", status="resolved",
                 transitions=["before"], kind="technical")
    payload = dict(options=[option, dict(option, version=1)],
                   objections=[issue, dict(issue, status="awaiting_review"), dict(issue, option_version=2)])
    data = compact_board_context(payload, "A", 2)
    assert data["options"][0] == option and "features" not in data["options"][1]
    old, pending, current = data["objections"]
    assert set(old) == {"id", "kind", "status", "summary"}
    assert pending["reason"] == current["reason"] == issue["reason"]
    assert "transitions" not in pending and issue["transitions"]
    folded, _ = prepare_input("", {"history": ["x" * 10000, "last"]}, "", 100)
    assert folded["history"][-1] == "last" and estimate_tokens(folded) < 100


def test_prefix_guard_and_migration(tmp_path):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("测试上下文", config)
    service.store.begin(run)
    runner = ModelRunner(service.store, run, config)
    systems = []

    def fake(**kw):
        systems.append(kw["messages"][0]["content"].encode())
        cached = ({"prompt_tokens_details": {"cached_tokens": 40}} if len(systems) == 1
                  else {"prompt_cache_hit_tokens": 20})
        return NS(usage=NS(model_dump=lambda **_: dict(prompt_tokens=100, total_tokens=110,
                                                        completion_tokens=10, **cached)),
                  choices=[NS(finish_reason="stop", message=NS(content=Frame(
                      audience="学生", goal="核验", constraints="本地").model_dump_json()))])

    runner.client = NS(chat=NS(completions=NS(create=fake)))
    runner.run("chat_frame", "pm", {"round": 1}, Frame)
    runner.funnel_context = {"active_candidates": ["A"]}
    runner.run("chat_frame", "pm", {"round": 2}, Frame)
    with pytest.raises(ContextBudgetExceeded):
        runner.run("chat_frame", "pm", {"text": "大" * 50000}, Frame)
    assert len(systems) == 2 and systems[0] == systems[1]
    assert [c["cached_tokens"] for c in service.store.call_log(run)] == [40, 20]
    with service.store.connect(write=True) as db:
        db.execute("ALTER TABLE calls DROP COLUMN cached_tokens")
    metrics = Service(tmp_path).run_metrics(run)
    assert metrics["totals"]["cached_tokens"] == 60
    assert metrics["prompt_cache_hit_rate"] == 0.3


def test_large_plan_repair_keeps_evidence_and_original(tmp_path, monkeypatch):
    from integration.planning import PlanRepair

    service = Service(tmp_path)
    config = RunConfig(max_context_tokens=48000)
    run = service.create("会议室修复", config)
    service.store.begin(run)
    runner = ModelRunner(service.store, run, config)
    source = {
        "规格": {"requirements": [{"id": "R1", "acceptance": "需" * 2000}]},
        "任务计划": {"tasks": ["原" * 7000]},
        "重大评审问题": ["核对接口与集成契约"],
        "已有技术报告": {"背景": "长" * 46000, "接口与集成契约": "完整原文"},
        "硬约束原文": "不可重复预约",
    }
    source["需求基线"] = source["规格"]["requirements"]

    def reply(phase, role, payload):
        for key in ("规格", "任务计划", "重大评审问题", "硬约束原文"):
            assert payload[key] == source[key]
        assert payload["已有技术报告"] == {"接口与集成契约": "完整原文"}
        return {"summary": "已核对"}

    monkeypatch.setattr("integration.models.mock_reply", reply)
    runner.run("plan_repair", "tech", source, PlanRepair)
    assert len(source["已有技术报告"]) == 2 and source["需求基线"]
    with pytest.raises(ContextBudgetExceeded):
        runner.run("plan_repair", "tech", {**source, "任务计划": "大" * 50000}, PlanRepair)

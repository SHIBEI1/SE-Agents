import pytest

from integration import models
from integration.mock import mock_reply
from integration.schemas import MAX_MODEL_CALLS, ROLES, RunConfig
from integration.service import Service


@pytest.mark.parametrize("failure", ["network", "format"])
def test_resume_third_scorer(tmp_path, monkeypatch, failure):
    attempts = []
    interrupted = True

    def provider(phase, role, payload):
        if phase == "score":
            attempts.append(role)
            if interrupted and role == ROLES[2]:
                if failure == "format":
                    return {"assessments": []}
                raise models.ModelError("模拟连接中断")
        return mock_reply(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", provider)
    service = Service(tmp_path)
    run = service.create("四则运算计算器", RunConfig(workflow_mode="full", concurrency=1))
    row = service.execute(run)
    assert row["status"] == "failed" and row["stage"] == "score"
    assert attempts == list(ROLES[:2]) + [ROLES[2]] * (3 if failure == "format" else 1)
    interrupted = False
    attempts.clear()
    service = Service(tmp_path)
    assert service.execute(run)["status"] == "waiting_input"
    assert attempts == list(ROLES[2:])
    assert service.request(run)["kind"] == "funnel_tradeoff"
    board = service.store.board(run)
    assert set(board.scores) == set(ROLES)
    assert all(card.assessments[0].option_id == board.shortlist[0] for card in board.scores.values())
    log = service.store.call_log(run, include_cached=True)
    hits = [r for r in log if r["status"] == "cached"]
    assert [r["role"] for r in hits] == list(ROLES[:2])
    assert all(r["tokens"] == 0 for r in hits)
    assert service.run_metrics(run)["totals"]["calls"] == len(log) - 2
    with service.store.connect() as db:
        assert service.store._usage(db, run)["n"] == len(log) - 2


def test_estimates_follow_active_limits(tmp_path):
    service = Service(tmp_path)
    key = service.create("四则运算", RunConfig(workflow_mode="full", max_calls=51))
    preview = service.estimate_stage_cost(key, "full")
    assert preview["max_calls"] == 51
    assert set(preview["models"]) == set(ROLES)
    build = service.estimate_stage_cost(key, "build", config=RunConfig(mode="api", model="local"))
    assert build["models"] == {"tech": "local", "devil": "local"}
    assert build["initial_calls"] == 80 and build["max_calls"] == MAX_MODEL_CALLS
    assert service.store.call_log(key) == []

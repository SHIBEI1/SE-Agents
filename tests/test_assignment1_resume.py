import pytest
from assignment1.benchmark import CASES

from integration.cli import describe
from integration.mock import mock_reply
from integration.schemas import Frame, RunConfig, StageBudget
from integration.service import Service


def make_run(service, **settings):
    case = CASES["study"]
    return service.create(case.idea, RunConfig(workflow_mode="full", **settings), case.frame)


@pytest.mark.parametrize(
    ("limits", "kind", "phase", "new_limit"),
    [
        ({"max_calls": 2}, "calls", None, 100),
        ({"max_tokens": 100}, "tokens", None, 160_000),
        ({"max_seconds": 1}, "seconds", None, 1800),
        ({"stage_budgets": {"problem": StageBudget(max_calls=2)}}, "calls", "problem", 20),
    ],
)
def test_resume_increases_only_the_triggering_limit(tmp_path, limits, kind, phase, new_limit):
    service = Service(tmp_path)
    run_id = make_run(service, concurrency=1, **limits)
    if kind == "seconds":
        with service.store.connect(write=True) as db:
            db.execute("UPDATE runs SET elapsed=1 WHERE id=?", (run_id,))
    stopped = service.execute(run_id)
    assert stopped["status"] == "partial"
    board = service.store.board(run_id)
    assert board.deliberation.convergence.status == "BUDGET_EXHAUSTED"
    assert (board.deliberation.pause.kind, board.deliberation.pause.phase) == (kind, phase)
    assert describe(service, run_id)["pause"]["kind"] == kind
    original_calls = service.store.call_log(run_id)
    original_config = service.config(run_id).model_dump()
    with pytest.raises(ValueError, match="提高触发停机"):
        service.execute(run_id, budget_revision=stopped["revision"])

    # A fresh service instance must be able to resume the on-disk checkpoint.
    service = Service(tmp_path)
    resumed = service.execute(run_id, budget_revision=stopped["revision"], resume_limit=new_limit)
    assert resumed["status"] == "waiting_input"
    assert service.request(run_id)["kind"] == "proposal_confirm"
    assert resumed["elapsed"] >= stopped["elapsed"]
    calls = service.store.call_log(run_id)
    assert calls[:len(original_calls)] == original_calls
    assert all(sum(call["task"] == old["task"] for call in calls) == 1 for old in original_calls)
    assert service.store.board(run_id, stopped["revision"]) == board
    assert service.store.board(run_id).deliberation.pause is None
    target = original_config["stage_budgets"][phase] if phase else original_config
    target[f"max_{kind}"] = new_limit
    assert service.config(run_id).model_dump() == original_config


def test_round_resume_keeps_open_issues_and_prioritizes_unanswered_batch(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "critique" and role in {"tech", "devil"}:
            reply["objections"] = [
                {"option_id": item["id"], "kind": "technical", "severity": "major",
                 "reason": f"并发路径 {index} 仍需验证。", "action": "提交可复核的方案。"}
                for item in payload["options"]
                for index in (range(4) if role == "tech" else range(4, 8))
            ]
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run_id = make_run(service, decision_policy=False, max_negotiation_rounds=1)
    stopped = service.execute(run_id)
    saved = service.store.board(run_id)
    assert stopped["stage"] == "convergence_check" and stopped["status"] == "partial"
    assert saved.deliberation.negotiation_round == 1
    assert saved.deliberation.pause.kind == "rounds"
    untouched = {item.id for item in saved.objections if item.kind == "technical" and item.status == "open"}
    assert untouched and untouched <= set(saved.deliberation.convergence.pending_ids)
    assert saved.proposal is None
    before_calls = service.store.call_log(run_id)

    resumed = Service(tmp_path).execute(run_id, budget_revision=stopped["revision"], resume_limit=3)
    current = service.store.board(run_id)
    assert resumed["status"] == "partial"
    assert current.deliberation.negotiation_round == 2
    assert current.deliberation.convergence.status == "STAGNATED"
    assert current.deliberation.pause is None and current.proposal is None
    later_events = current.deliberation.events[len(saved.deliberation.events):]
    assert untouched <= {ref for event in later_events if event.relation == "responds_to" for ref in event.target_ids}
    assert untouched <= set(current.deliberation.convergence.pending_ids)
    assert service.store.call_log(run_id)[:len(before_calls)] == before_calls
    assert service.store.board(run_id, stopped["revision"]) == saved
    with pytest.raises(ValueError, match="没有可恢复"):
        service.execute(run_id, budget_revision=resumed["revision"], resume_limit=4)


def test_graph_step_stop_resumes_from_checkpoint(tmp_path, monkeypatch):
    service = Service(tmp_path)
    run_id = make_run(service)
    graph_config = Service.graph_config
    with monkeypatch.context() as local:
        local.setattr(Service, "graph_config", staticmethod(
            lambda run_id, config: {**graph_config(run_id, config), "recursion_limit": 4},
        ))
        stopped = service.execute(run_id)
    assert stopped["status"] == "partial"
    board = service.store.board(run_id)
    assert board.deliberation.pause.kind == "graph_steps"
    assert board.deliberation.convergence.status == "BUDGET_EXHAUSTED"
    calls = service.store.call_log(run_id)
    assert calls

    resumed = service.execute(run_id, budget_revision=stopped["revision"])
    assert resumed["status"] == "waiting_input"
    assert service.request(run_id)["kind"] == "proposal_confirm"
    assert service.store.call_log(run_id)[:len(calls)] == calls
    assert service.store.board(run_id, stopped["revision"]) == board
    assert service.store.board(run_id).deliberation.pause is None


def test_model_budget_during_chat_restores_the_same_human_request(tmp_path, monkeypatch):
    service = Service(tmp_path)
    baseline = make_run(service)
    assert service.execute(baseline)["status"] == "waiting_input"
    run_id = make_run(service, max_calls=len(service.store.call_log(baseline)))
    assert service.execute(run_id)["status"] == "waiting_input"
    request = service.request(run_id)
    calls = service.store.call_log(run_id)

    def parse_with_model(request, message, replies, runner):
        runner.run("chat_frame", "pm", {"content": message}, Frame)

    monkeypatch.setattr("integration.service.chat_answer", parse_with_model)
    stopped = service.execute(run_id, chat=(request["id"], "需要进一步确认。"))
    assert stopped["status"] == "partial"
    assert service.store.board(run_id).deliberation.pause.kind == "calls"
    resumed = service.execute(run_id, budget_revision=stopped["revision"], resume_limit=100)
    assert resumed["status"] == "waiting_input" and service.request(run_id) == request
    assert service.store.board(run_id).deliberation.pause is None
    assert service.store.call_log(run_id) == calls

    declined = service.execute(run_id, {
        "request_id": request["id"], "value": {"stop": True}, "reason": "暂停确认。",
    })
    assert declined["status"] == "partial"

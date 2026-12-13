import copy

import pytest
from test_assignment1_deliberation import answer, start

from integration.mock import OPTIONS, mock_reply
from integration.service import Service


def test_practical_signoff_keeps_stale_refusal_as_reservation(tmp_path, monkeypatch):
    attempts = []

    def provider(phase, role, payload):
        if phase == "signoff" and role == "tech":
            verified = next(ref for ref, passed in payload["conditions"].items() if passed)
            assert verified not in payload["allowed_block_basis_ids"]
            attempts.append(verified)
            return {"verdict": "block", "reason": "旧评审要求再检查该条件。",
                    "basis_ids": [verified], "repair": "检查旧条件。"}
        if phase == "signoff":
            return {"verdict": "approve", "reason": "首版可实施。"}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, practical_review=True)
    assert row["status"] == "waiting_input"
    assert not service.request(run)["payload"].get("approval_blocked")
    assert len(attempts) == 1
    assert service.store.board(run).signoffs["tech"].verdict == "accept_with_reservation"


def test_practical_signoff_retries_invalid_output_only_once_across_resume(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        if phase == "signoff" and role == "tech":
            return {"verdict": "block", "reason": "可能有风险。"}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, practical_review=True)
    assert row["status"] == "failed"
    row = service.execute(run)
    assert row["status"] == "failed"
    assert "停止重复校验" in row["error"]
    calls = [row for row in service.store.call_log(run) if row["task"].startswith("signoff:tech:")]
    assert [row["status"] for row in calls] == ["invalid_output", "invalid_output"]


@pytest.mark.parametrize("scenario", ["rejected", "unmet_nonfact", "conditional"])
def test_proposal_confirmation_separates_refusal_from_verifiable_conditions(tmp_path, monkeypatch, scenario):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "diverge":
            reply = copy.deepcopy(reply)
            for option in reply["options"]:
                option["assumptions"] = copy.deepcopy(OPTIONS["integration"]["assumptions"])
        if phase == "critique" and role == "devil" and scenario == "unmet_nonfact":
            reply["objections"] = [
                {"option_id": item["id"], "kind": "technical", "severity": "minor",
                 "reason": "日志轮转还没有写入方案。", "action": "选择日志轮转方案。"}
                for item in payload["options"]
            ]
        if phase == "signoff" and role == "devil":
            if scenario == "rejected":
                return {"verdict": "reject", "reason": "当前草案没有保留人工退路。", "condition_ids": []}
            if scenario == "unmet_nonfact":
                item = next(item for item in payload["objections"] if item["kind"] == "technical")
                return {"verdict": "conditional", "reason": "需要先确定日志轮转。", "condition_ids": [item["id"]]}
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, **({"decision_policy": False} if scenario == "unmet_nonfact" else {}))
    assert row["status"] == "waiting_input"
    request = service.request(run)
    assert request["kind"] == "proposal_confirm"
    if scenario != "conditional":
        assert request["payload"]["approval_blocked"]
        reason = "人工退路" if scenario == "rejected" else "日志轮转"
        board = service.store.board(run)
        assert any(reason in text for text in board.proposal_review_issues)
        with pytest.raises(ValueError, match="签署"):
            answer(service, run, approve=True, risk_ack=True)
        assert service.request(run)["id"] == request["id"]
        assert not any(item["task"].startswith("requirements_spec:") for item in service.store.call_log(run))
    else:
        assert not request["payload"].get("approval_blocked")
        assert request["payload"]["needs_risk_ack"]
        with pytest.raises(ValueError, match="遗留风险"):
            answer(service, run, approve=True)
        answer(service, run, approve=True, risk_ack=True)
        assert any(item["task"].startswith("requirements_spec:") for item in service.store.call_log(run))


def test_long_signoff_reasons_reach_blocked_proposal_confirmation(tmp_path, monkeypatch):
    reasons = {"pm": "尚未解决。" * 480, "devil": "仍需复核。" * 300}

    def provider(phase, role, payload):
        if phase == "signoff" and role in reasons:
            return {"verdict": "reject", "reason": reasons[role], "condition_ids": []}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, autonomous_intake=True)

    assert row["status"] == "waiting_input"
    request = service.request(run)
    assert request["kind"] == "proposal_confirm"
    assert request["payload"]["approval_blocked"]

    board = service.store.board(run)
    assert board.deliberation.convergence.status == "STAGNATED"
    blockers = request["payload"]["approval_blocking_reasons"]
    assert blockers == board.proposal_review_issues
    assert all(any(item.endswith(reason) for item in blockers) for reason in reasons.values())

    with pytest.raises(ValueError, match="签署"):
        answer(service, run, approve=True, risk_ack=True)
    assert service.request(run)["id"] == request["id"]

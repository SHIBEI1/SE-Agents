import copy

import pytest
from assignment1.chat import chat_answer, structured_reply
from test_assignment1_decision_policy import IDEA, start
from test_assignment1_deliberation import answer
from test_engineering import design

from integration.human import validate_answer
from integration.mock import OPTIONS, mock_reply
from integration.service import Service


def _provider(phase, role, payload):
    if phase == "requirements_spec":
        return design()
    reply = copy.deepcopy(mock_reply(phase, role, payload))
    if phase == "diverge":
        for option in reply["options"]:
            option["assumptions"] = copy.deepcopy(OPTIONS["integration"]["assumptions"])
    return reply


def _attest_value(request):
    payload = request["payload"]
    return {
        "snapshot": payload["snapshot"],
        "confirmor": "课程验收老师",
        "conditions": [
            {
                "ref": ref,
                "verdict": "supported",
                "source": "平台方已签字的接口授权书（书面）",
                "excerpt": "已获授权使用公开数据源，可作为首版的数据依据。",
            }
            for ref in payload["conditions"]
        ],
    }


def test_condition_attestation_releases_after_human_written_confirmation(tmp_path, monkeypatch):
    monkeypatch.setattr("integration.models.mock_reply", _provider)
    service = Service(tmp_path)
    run, row = start(service, condition_attestation=True)
    assert row["status"] == "waiting_input"
    assert service.request(run)["kind"] == "proposal_confirm"
    assert answer(service, run, approve=True, risk_ack=True)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "requirements_confirm"

    # 批准条件性规格后，不停在裸 partial：停下请求人工书面确认待验证条件。
    row = service.execute(run, {
        "request_id": service.request(run)["id"],
        "reason": "确认产品方向与条件性规格",
        "value": {"snapshot": service.request(run)["payload"]["snapshot"], "approve": True},
    })
    assert row["status"] == "waiting_input", row.get("error")
    request = service.request(run)
    assert request["kind"] == "condition_attest"
    assert request["payload"]["conditions"]

    # 提交逐条书面确认：actor 为 human。
    row = service.execute(run, {
        "request_id": request["id"],
        "reason": "逐条书面确认数据来源与授权",
        "value": _attest_value(request),
    })
    assert row["status"] == "waiting_input", row.get("error")
    board = service.store.board(run)
    sources = [item for item in board.decisions if item.kind == "condition_attest"]
    assert len(sources) == 1 and sources[0].actor == "human"
    # 证据被登记为 supported，供独立复核据此关闭条件。
    assert any(item.judgment == "supported" for item in board.evidence)
    assert board.deliberation.convergence.status == "CONVERGED"

    # 复核后原批准失效，重新确认提案和规格；规格重新生成时条件应已解除。
    assert service.request(run)["kind"] == "proposal_confirm"
    answer(service, run, approve=True)
    assert service.request(run)["kind"] == "requirements_confirm"
    service.execute(run, {
        "request_id": service.request(run)["id"], "reason": "确认解除条件后的规格",
        "value": {"snapshot": service.request(run)["payload"]["snapshot"], "approve": True},
    })
    released = service.store.board(run)
    context = released.engineering.requirements.decision_context
    assert context.execution_status == "ready" and not context.verification_conditions
    assert released.outcome != "partial"
    # 门禁打开后流程确实继续进入后续编写阶段，而不是停在条件性规格的 partial。
    assert any(
        entry["task"].startswith("report_scope:") for entry in service.store.call_log(run)
    )


def test_condition_attestation_actor_and_fields_are_enforced(tmp_path, monkeypatch):
    monkeypatch.setattr("integration.models.mock_reply", _provider)
    service = Service(tmp_path)
    run, _ = start(service, condition_attestation=True)
    answer(service, run, approve=True, risk_ack=True)
    request = service.request(run)
    assert request["kind"] == "requirements_confirm"
    service.execute(run, {
        "request_id": request["id"], "reason": "确认规格",
        "value": {"snapshot": request["payload"]["snapshot"], "approve": True},
    })
    request = service.request(run)
    assert request["kind"] == "condition_attest"

    # 缺确认人 / 缺依据 / 漏确认项都应被拒绝（不会把门禁放松给空签名）。
    complete = _attest_value(request)
    bad = copy.deepcopy(complete)
    bad["confirmor"] = ""
    with pytest.raises(ValueError):
        validate_answer(request, {
            "request_id": request["id"], "reason": "x", "value": bad,
            "actor": "human", "answered_at": 0,
        })
    bad = copy.deepcopy(complete)
    bad["conditions"][0]["source"] = ""
    with pytest.raises(ValueError):
        validate_answer(request, {
            "request_id": request["id"], "reason": "x", "value": bad,
            "actor": "human", "answered_at": 0,
        })
    bad = copy.deepcopy(complete)
    bad["conditions"] = bad["conditions"][:-1]
    with pytest.raises(ValueError):
        validate_answer(request, {
            "request_id": request["id"], "reason": "x", "value": bad,
            "actor": "human", "answered_at": 0,
        })
    assert IDEA  # keep reference used


def test_refuted_written_confirmation_does_not_release_the_gate(tmp_path, monkeypatch):
    monkeypatch.setattr("integration.models.mock_reply", _provider)
    service = Service(tmp_path)
    run, _ = start(service, condition_attestation=True)
    answer(service, run, approve=True, risk_ack=True)
    request = service.request(run)
    service.execute(run, {
        "request_id": request["id"], "reason": "确认规格",
        "value": {"snapshot": request["payload"]["snapshot"], "approve": True},
    })
    request = service.request(run)
    assert request["kind"] == "condition_attest"
    refuted = _attest_value(request)
    for item in refuted["conditions"]:
        item.update(verdict="refuted", source="平台方书面回复",
                    excerpt="平台明确不提供公开接口授权。")
    row = service.execute(run, {
        "request_id": request["id"], "reason": "提交反驳性书面依据", "value": refuted,
    })
    board = service.store.board(run)
    # 反驳性确认不能解除条件：流程停在 partial，不会进入后续编写阶段。
    assert row["status"] == "partial"
    assert board.outcome == "partial"
    assert board.deliberation.convergence.status != "CONVERGED"
    assert board.engineering.requirements.decision_context.execution_status == "conditional"
    assert not any(
        entry["task"].startswith("report_scope:") for entry in service.store.call_log(run)
    )


def test_chat_reply_round_trips_condition_attestation():
    request = {
        "id": "REQ-1", "kind": "condition_attest",
        "payload": {
            "snapshot": "abc123", "idea": "想法",
            "conditions": {"ASM-001-1": "外部平台提供接口。", "OBJ-002": "需取得授权。"},
        },
    }
    text = (
        "确认人：课程验收老师\n"
        "ASM-001-1 | 支持 | 平台授权书 | 已获授权使用公开接口。\n"
        "OBJ-002 | 支持 | 平台授权书 | 授权说明涵盖首版所需数据。"
    )
    reply = chat_answer(request, text, [], None)
    assert reply["value"]["confirmor"] == "课程验收老师"
    assert [item["ref"] for item in reply["value"]["conditions"]] == ["ASM-001-1", "OBJ-002"]
    assert all(item["verdict"] == "supported" for item in reply["value"]["conditions"])
    assert structured_reply(reply) == text

    with pytest.raises(ValueError):
        chat_answer(request, "确认人：老师\nASM-001-1 | 支持 | 只有来源", [], None)

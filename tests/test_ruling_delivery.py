import pytest
from test_assignment1_deliberation import answer, start

from integration.mock import mock_reply
from integration.service import Service

CHOICE = "数据来源无法确认时，转交人工登记。禁止自动分配。"
OPPOSITE = "数据来源无法确认时，跳过人工登记并自动分配。"


@pytest.mark.parametrize("scenario", ["opposite_ruling", "confirmed_id"])
def test_major_ruling_and_confirmed_requirement_id_follow_formal_path(tmp_path, monkeypatch, scenario):
    text = OPPOSITE if scenario == "opposite_ruling" else CHOICE
    identifier = "REQ-LOOKUP" if scenario == "confirmed_id" else "R01"
    requirement = {"id": identifier, "description": text, "acceptance": f"提交缺少来源的记录。{text}",
                   "priority": "Must"}
    draft = {
        "title": "来源核查与登记", "overview": "查询开放空间并记录来源。",
        "requirements": [requirement],
        "modules": [{"id": "MOD01", "name": "查询", "responsibility": text, "requirement_ids": [identifier]}],
        "interfaces": [], "constraints": [], "assumptions": [],
    }
    prose = ("用户查询开放空间，系统保存来源和查询状态。提交后向用户展示处理结果。 " * 8) + text
    trace_sources = []

    def provider(phase, role, payload):
        if phase in {"requirements_spec", "engineering_design"}:
            if payload.get("已确认需求"):
                return {**draft, "requirements": payload["已确认需求"]["requirements"]}
            return draft
        if phase == "requirement_trace":
            trace_sources[:] = [item["id"] for item in payload["design_decisions"]]
            return {"links": [{"requirement_id": identifier, "source_ids": list(trace_sources),
                               "rationale": "实现同一条人工裁决。"}]}
        if phase == "report_scope":
            return {"sections": dict.fromkeys(payload["目录"], prose),
                    "assumptions": [{"topic": "材料", "recommendation": "核查来源", "rationale": "保护记录",
                                     "verify": "提交一条记录", "alternative": "人工登记"}],
                    "requirements": [{"id": identifier, "priority": "必须", "actor": "用户",
                                      "behavior": requirement["description"], "acceptance": requirement["acceptance"]}]}
        if phase == "report_architecture":
            return {"content": prose}
        if phase == "report_delivery":
            return {"sections": dict.fromkeys(payload["目录"], prose)}
        if phase == "report_tests":
            return {"tests": [{"requirements": [identifier], "scenario": "数据来源无法确认",
                               "action": "提交缺少来源的记录", "expected": CHOICE}] * 5}
        if phase == "report_review":
            return {"findings": []}
        reply = mock_reply(phase, role, payload)
        if phase == "critique":
            reply["objections"] = [
                {"option_id": item["id"], "kind": "requirement", "severity": "major",
                 "reason": "缺少数据来源时如何处理。", "action": "请用户决定退路。"}
                for item in payload["options"]
            ] if role == "user" else []
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, decision_policy=False)
    assert row["status"] == "waiting_input"
    request = service.request(run)
    assert request["kind"] == "resolve"
    service.execute(run, {"request_id": request["id"], "reason": "确认人工退路", "value": {"choice": CHOICE}})
    row = answer(service, run, approve=True, risk_ack=True)
    if scenario == "opposite_ruling":
        board = service.store.board(run)
        assert row["status"] in {"failed", "partial"}
        assert board.engineering.requirements is None
        assert "裁决" in (row["error"] or board.stop_reason)
        return
    assert row["status"] == "waiting_input"
    assert service.request(run)["kind"] == "requirements_confirm"
    row = answer(service, run, approve=True)
    assert row["status"] == "waiting_input", row["error"]
    assert service.request(run)["kind"] == "design_confirm"
    board = service.store.board(run)
    assert trace_sources
    assert board.engineering.design.requirements[0].id == "REQ-LOOKUP"
    assert CHOICE in board.engineering.design.requirements[0].acceptance
    assert CHOICE in board.engineering.design.modules[0].responsibility
    assert "REQ-LOOKUP" in board.technical_report.sections["需求与测试追踪"]

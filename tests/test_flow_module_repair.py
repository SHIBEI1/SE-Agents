import pytest
from assignment1 import funnel, scope_repair, traceability
from test_funnel_contract import answer, start, to_scope

from integration import models
from integration.mock import mock_reply
from integration.planning import DesignSpecification, missing_flow_modules, validate_spec
from integration.schemas import Blackboard
from integration.service import Service


def add_flows(data):
    first = data["modules"][0]
    data["modules"] = [first, dict(first, id="Storage"), dict(first, id="History")]
    data["interfaces"] = [
        dict(id="I03", name="查询", source_module=first["id"], target_module="Storage", contract="返回查询结果"),
        dict(id="External", name="读取", source_module="Storage", target_module=None, contract="读取公开数据"),
    ]
    data["entities"] = [dict(id="E01", name="记录", module_id="History", fields=["时间"])]
    data["flows"] = [
        dict(id="B03", requirement_id=first["requirement_ids"][0], module_ids=[first["id"]],
             interface_ids=["I03", "External"], steps=["查询开放空间"]),
        dict(id="B06", requirement_id=first["requirement_ids"][0], module_ids=[first["id"]],
             interface_ids=["I03"], entity_ids=["E01"], steps=["读取记录"]),
    ]
    return data


def provider(task, role, payload):
    data = mock_reply(task, role, payload)
    return add_flows(data) if task in {"requirements_spec", "engineering_design"} else data


def test_flow_dependencies_and_invalid_references():
    spec = DesignSpecification.model_validate(add_flows(dict(
        title="查询", overview="空间查询",
        requirements=[dict(id="R1", priority="Must", description="查询", acceptance="输入日期后，列表展示开放空间名称和时间")],
        modules=[dict(id="M1", name="查询", responsibility="读取", requirement_ids=["R1"])],
    )))
    board = Blackboard(idea="测试")
    with pytest.raises(ValueError, match="B03 未覆盖接口端点 I03"):
        validate_spec(spec)
    assert missing_flow_modules(spec) == {"B03": ["Storage"], "B06": ["Storage", "History"]}
    assert scope_repair.complete_flow_modules(board, spec, "requirements_spec", 0) is spec
    fixed = scope_repair.complete_flow_modules(board, spec, "requirements_spec", 1)
    validate_spec(fixed)
    assert spec.flows[0].module_ids == ["M1"]
    assert fixed.flows[1].module_ids == ["M1", "Storage", "History"]
    assert missing_flow_modules(fixed) == {}
    fixed.interfaces[0].target_module = "Missing"
    with pytest.raises(ValueError, match="模块不存在"):
        validate_spec(scope_repair.complete_flow_modules(board, fixed, "requirements_spec", 1))


def test_generated_requirements_and_design_reach_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "mock_reply", provider)
    service, run = start(tmp_path)
    to_scope(service, run)
    row = answer(service, run, choice="accept")
    assert row["stage"] == "plan_confirm", service.store.board(run).stop_reason
    board = service.store.board(run)
    for doc in (board.engineering.requirements, board.engineering.design):
        validate_spec(doc)
        assert doc.flows[1].module_ids[-2:] == ["Storage", "History"]
    assert {r["stage"] for r in funnel.state(board).repairs if r["action"] == "complete_flow_modules"} == {
        "requirements_spec", "engineering_design"}
    traceability.verify_delivery(board, with_plan=True)


def test_recover_previously_failed_checkpoint(tmp_path, monkeypatch):
    def with_assumptions(task, role, payload):
        data = provider(task, role, payload)
        if task == "requirements_spec":
            data["assumptions"] = ["用户使用浏览器。"]
        return data

    monkeypatch.setattr(models, "mock_reply", with_assumptions)
    with monkeypatch.context() as legacy:
        legacy.setattr(scope_repair, "complete_flow_modules", lambda board, spec, *args: spec)
        service, run = start(tmp_path)
        to_scope(service, run)
        assert answer(service, run, choice="accept")["status"] == "partial"
        row = service.execute(run)
        assert row["stage"] == "recover_requirements" and row["status"] == "partial"
    service = Service(tmp_path)
    before = service.store.board(run)
    assert service.can_recover_requirements(row, before)
    calls = service.store.call_log(run)
    row = service.execute(run)
    after = service.store.board(run)
    assert row["status"] == "waiting_input", after.stop_reason
    assert service.request(run)["kind"] in {"requirements_confirm", "funnel_assumption"}
    assert service.store.call_log(run) == calls
    assert funnel.state(before).baseline == funnel.state(after).baseline
    assert before.engineering.requirements.requirements == after.engineering.requirements.requirements
    validate_spec(after.engineering.requirements)
    assert not after.engineering.requirements_approval

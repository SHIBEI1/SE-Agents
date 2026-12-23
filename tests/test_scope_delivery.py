import pytest
from assignment1 import funnel
from test_funnel_contract import answer, start, to_scope

from integration import models
from integration.mock import mock_reply
from integration.schemas import StageBudget
from integration.service import Service


@pytest.mark.parametrize("stalled", [True, False])
def test_patch_only_missing_row_and_resume(tmp_path, monkeypatch, stalled):
    calls = []
    first = {}

    def provider(task, role, payload):
        calls.append(task)
        reply = mock_reply(task, role, payload)
        if task == "requirements_spec":
            first.update(reply["requirements"][0])
            reply["requirements"].pop()
        if task == "scope_repair":
            assert len(payload["targets"]) == 1 and first["id"] not in payload["targets"]
            if stalled:
                reply["requirements"][0]["acceptance"] = "待定"
        return reply

    monkeypatch.setattr(models, "mock_reply", provider)
    service, run = start(tmp_path, stage_budgets={"specification": StageBudget(max_calls=1)})
    to_scope(service, run)
    row = answer(service, run, choice="accept")
    assert row["execution_status"] == "PAUSED"
    before = service.store.board(run)
    f = funnel.state(before)
    assert f.spec_status == "VALIDATING" and f.pending_draft["requirements"][0] == first
    service = Service(tmp_path)
    result = service.execute(run, budget_revision=row["revision"], resume_limit=24)
    board = service.store.board(run)
    f = funnel.state(board)
    assert calls.count("requirements_spec") == calls.count("scope_repair") == 1
    assert sum(d.kind == "funnel_tradeoff" for d in board.decisions) == 1
    if stalled:
        assert f.spec_status == "BLOCKED" and f.issues[0].feature_id
        assert not board.engineering.design and not board.engineering.requirements_approval
    else:
        assert result["stage"] == "plan_confirm", result
        assert board.engineering.requirements.requirements[0].model_dump() == first
        assert f.spec_status == "FROZEN_WITH_NOTES"
        assert f.baseline == funnel.state(before).baseline



def test_dirty_delivery_and_binding(tmp_path, monkeypatch):
    from assignment1 import traceability

    def provider(task, role, payload):
        data = mock_reply(task, role, payload)
        if task == "requirements_spec":
            assert "选定方案" not in payload
            data["overview"] = "首版不支持预约，后续版本考虑实现。"
            data["requirements"].append(dict(id="R9", priority="Could", description="预订座位",
                                             acceptance="生成预订记录"))
            data["modules"][0]["requirement_ids"].append("R9")
        if task == "report_scope":
            data["requirements"].append(dict(data["requirements"][0], id="R9", behavior="自动预约"))
        if task == "report_architecture":
            data["content"] += "首版新增AI 推荐。"
        if task == "report_tests":
            data["tests"][0]["action"] = "自动预约"
        if task == "report_review":
            data["findings"] = [{"severity": "一般", "issue": "缺少预约", "fix": "新增预约"}]
        if task == "engineering_design":
            data["modules"][0]["responsibility"] = "数据库查询、缓存、接口和错误处理。提供智能推荐。"
            data["modules"].append(dict(data["modules"][0], id="Bad", name="预约模块"))
        if task == "task_decompose":
            data["tasks"].append(dict(data["tasks"][0], id="T9", title="实现AI推荐"))
            data["tasks"][1]["depends_on"].append("T9")
        return data

    monkeypatch.setattr(models, "mock_reply", provider)
    service, run = start(tmp_path)
    to_scope(service, run)
    row = answer(service, run, choice="accept", excluded_features=["预约"], deferred_features=["AI 推荐"])
    assert row["stage"] == "plan_confirm", row
    board = service.store.board(run)
    f = funnel.state(board)
    eng = board.engineering
    assert f.scope_status == "FROZEN" and f.spec_status == "FROZEN_WITH_NOTES"
    assert {doc.scope_hash for doc in (eng.requirements, board.technical_report, eng.design, eng.plan)} == {
        f.baseline.scope_hash
    }
    assert {r.id: r.description for r in eng.design.requirements} == dict(f.baseline.required_features)
    assert "首版不支持预约" in eng.requirements.overview
    assert "数据库查询、缓存、接口和错误处理" in eng.design.modules[0].responsibility
    assert len(eng.design.modules) == 1 and "智能推荐" not in eng.design.modules[0].responsibility
    assert "AI 推荐" not in str(board.technical_report.sections)
    assert "预约" not in str(board.technical_report.test_cases)
    assert "已隔离" in board.technical_report.sections["独立审查与遗留问题"]
    assert len(board.technical_report.test_cases) == len(f.required_features)
    assert "T9" not in eng.plan.model_dump_json() and "推荐" not in eng.plan.model_dump_json()
    traceability.verify_delivery(board, with_plan=True)
    assert not any(c["task"].startswith("scope_repair:") for c in service.store.call_log(run))
    f.stage_snapshots[-1].timestamp += 5
    f.repairs.append({"warning": "test"})
    funnel.guard(board)
    legacy = board.model_dump()
    old = legacy["deliberation"]["funnel_state"]
    old.pop("baseline")
    old["stage_snapshots"][-1].pop("scope_hash")
    legacy["engineering"]["design"].pop("scope_hash")
    migrated = type(board).model_validate(legacy)
    funnel.guard(migrated)
    assert funnel.state(migrated).baseline == f.baseline
    funnel.validate_spec(migrated, migrated.engineering.design)
    eng.plan.scope_hash = "stale"
    with pytest.raises(ValueError, match="计划范围"):
        traceability.verify_delivery(board, with_plan=True)
    f.baseline = f.baseline.model_copy(update={"version": 77})
    with pytest.raises(ValueError, match="冻结基线"):
        funnel.guard(board)


def test_chapter_patch_only(tmp_path, monkeypatch):
    chapters = []

    def provider(task, role, payload):
        if task == "scope_repair":
            chapters.append(payload["chapter"])
            return {"content": "数据库通过索引查询空间，缓存不可用时回源读取；接口拒绝错误输入并返回错误码。" * 5}
        data = mock_reply(task, role, payload)
        if task == "report_architecture" and payload["当前章节"] == "系统架构与技术选型":
            data["content"] = "新增自动预约功能。" * 24
        return data

    monkeypatch.setattr(models, "mock_reply", provider)
    service, run = start(tmp_path)
    to_scope(service, run)
    row = answer(service, run, choice="accept")
    assert row["stage"] == "plan_confirm"
    assert chapters == ["系统架构与技术选型"]
    assert "回源读取" in service.store.board(run).technical_report.sections[chapters[0]]


@pytest.mark.parametrize("critical", [True, False])
def test_core_dependency_or_local_design_mapping(tmp_path, monkeypatch, critical):
    def provider(task, role, payload):
        data = mock_reply(task, role, payload)
        if critical and task == "requirements_spec":
            data["constraints"] = ["查询必须依赖自动预约且无替代方案"]
        if not critical and task == "engineering_design":
            data["modules"][0]["responsibility"] = "采用缓存降低查询负载"
            data["modules"][0]["requirement_ids"].pop()
        if task == "scope_repair":
            assert len(payload["modules_needed"]) == 1 and "targets" not in payload
        return data

    monkeypatch.setattr(models, "mock_reply", provider)
    service, run = start(tmp_path)
    to_scope(service, run)
    row = answer(service, run, choice="accept")
    board = service.store.board(run)
    f = funnel.state(board)
    if critical:
        assert f.spec_status == "BLOCKED" and row["execution_status"] == "FAILED"
        assert f.issues[0].code == "EXCLUDED_DEPENDENCY"
        assert board.technical_report is board.engineering.design is None
    else:
        assert row["stage"] == "plan_confirm", row
        assert len(board.engineering.design.modules) == 2
        assert any(a["action"] == "patch" for a in f.repairs)


def test_agent_cannot_replace_baseline(tmp_path, monkeypatch):
    from assignment1 import scope_repair

    def replace(model, board, draft):
        f = funnel.state(board)
        f.required_features.append("越权添加")
        funnel.guard(board)

    monkeypatch.setattr(scope_repair, "complete", replace)
    service, run = start(tmp_path)
    to_scope(service, run)
    row = answer(service, run, choice="accept")
    assert row["execution_status"] == "FAILED"
    board = service.store.board(run)
    f = funnel.state(board)
    assert f.spec_status == "BLOCKED" and f.issues[-1].code == "BASELINE_INTEGRITY"
    assert "越权添加" not in f.required_features
    funnel.guard(board)


def test_noncritical_condition_goes_through_original_confirmation(tmp_path, monkeypatch):
    from assignment1 import traceability

    original = traceability.decision_snapshot

    def conditional(board, option):
        decision = original(board, option)
        return decision.model_copy(update={
            "execution_status": "conditional", "verification_conditions": {"Q": "缓存实现待评估"},
        })

    monkeypatch.setattr(traceability, "decision_snapshot", conditional)
    service, run = start(tmp_path, condition_attestation=True)
    to_scope(service, run)
    answer(service, run, choice="accept")
    request = service.request(run)
    assert request["kind"] == "requirements_confirm"
    row = answer(service, run, approve=True, snapshot=request["payload"]["snapshot"])
    assert row["stage"] == "plan_confirm", row
    board = service.store.board(run)
    assert funnel.state(board).spec_status == "FROZEN_WITH_NOTES"
    assert board.engineering.design.decision_context.verification_conditions["Q"] == "缓存实现待评估"
    assert not any(d.kind == "condition_attest" for d in board.decisions)


def test_task_acceptance_rebinding_preserves_misplaced_cases(tmp_path, monkeypatch):
    from assignment1 import scope_repair

    def provider(task, role, payload):
        data = mock_reply(task, role, payload)
        if task == "task_decompose":
            code, test = data["tasks"]
            code["acceptance_ids"] = ["AC-" + code["requirement_ids"][0]]
            code["test_cases"] = [test["test_cases"].pop()]
        return data

    monkeypatch.setattr(models, "mock_reply", provider)
    service, run = start(tmp_path)
    to_scope(service, run)
    assert answer(service, run, choice="accept")["stage"] == "plan_confirm"
    board = service.store.board(run)
    plan = board.engineering.plan
    code, test = plan.tasks
    assert code.acceptance_ids == ["AC-" + ref for ref in code.requirement_ids]
    assert not code.test_cases
    assert {c.acceptance_id for c in test.test_cases} == set(code.acceptance_ids)
    assert any(r["action"] == "move_case" for r in funnel.state(board).repairs)
    assert scope_repair.clean_plan(board, plan, service.config(run)) == plan
    code.test_cases = [test.test_cases.pop()]
    plan.tasks.append(test.model_copy(update={"id": "second"}))
    with pytest.raises(ValueError, match="唯一的验收任务"):
        scope_repair.clean_plan(board, plan, service.config(run))

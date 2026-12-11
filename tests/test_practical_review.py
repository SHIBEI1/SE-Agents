from threading import Barrier

import pytest
from test_assignment1_decision_policy import start, tasks
from test_engineering import approve, engineering_replies  # noqa: F401

from integration import models
from integration.mock import mock_reply
from integration.schemas import ROLES, RunConfig
from integration.service import Service


def test_practical_review_defaults_to_real_full_workflow():
    assert RunConfig(mode="api", workflow_mode="full").uses_practical_review
    assert not RunConfig(mode="api", workflow_mode="planning").uses_practical_review
    assert not RunConfig().uses_practical_review
    assert not RunConfig(mode="api", workflow_mode="full", practical_review=False).uses_practical_review
    config = RunConfig(practical_review=True)
    assert config.negotiation_limit == config.initial_candidate_limit == 1


@pytest.mark.usefixtures("engineering_replies")
@pytest.mark.parametrize("idea", ["帮我做一个学校图书馆的图书借阅系统", "帮餐厅前台给顾客点餐"])
def test_practical_flow_retains_artifacts_and_reaches_build(tmp_path, monkeypatch, idea):
    service = Service(tmp_path)
    run, row = start(service, idea=idea, practical_review=True, max_calls=150, max_tokens=800_000)
    kinds = []
    for _ in range(6):
        request = service.request(run)
        if not request:
            break
        assert not request["payload"].get("approval_blocked"), row["error"]
        kinds.append(request["kind"])
        row = approve(service, run)
    assert kinds == ["proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"]
    assert row["status"] == "completed", row["error"]
    board = service.store.board(run)
    assert board.deliberation.problem and len(board.options) >= 3
    assert set(board.critiques) == set(board.scores) == set(board.signoffs) == set(ROLES)
    assert board.deliberation.design_decisions and board.deliberation.trace
    assert board.proposal and board.technical_report
    assert board.engineering.requirements and board.engineering.design and board.engineering.plan
    assert board.deliberation.negotiation_round <= 1
    assert service.can_build(row, board)


@pytest.mark.parametrize("failure,verdict", [
    ("missing_validation", "confirmed"), ("current_defect", "uncertain"),
])
def test_independent_validation_only_finding_does_not_keep_stale_veto(tmp_path, monkeypatch, failure, verdict):
    barrier = Barrier(2)

    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "signoff":
            # With two workers, each pair of independent reviews must overlap.
            barrier.wait(timeout=5)
            if role == "tech":
                return {
                    "verdict": "block", "reason": "还没有目标机器的运行日志。",
                    "design_quote": payload["allowed_design_quotes"][1],
                    "repair": "构建后在目标机器验收。",
                }
        if phase == "hard_block_review":
            return {"findings": [{
                "issue_id": item["id"], "verdict": verdict, "failure": failure,
                "rationale": "没有定位到当前设计的必然失败，保留为构建后验证。",
            } for item in payload["issues"]]}
        return reply

    monkeypatch.setattr(models, "mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, practical_review=True, max_calls=150, max_tokens=800_000)
    assert row["status"] == "waiting_input", row["error"]
    request = service.request(run)
    assert request["kind"] == "proposal_confirm" and not request["payload"]["approval_blocked"]
    board = service.store.board(run)
    assert board.signoffs["tech"].verdict == "accept_with_reservation"
    issue = next(item for item in board.objections if "运行日志" in item.reason)
    assert issue.status == "deferred" and issue.blocking_level == "P2"
    assert any(event.content == "还没有目标机器的运行日志。" for event in board.deliberation.events)
    assert len(tasks(service, run, "signoff")) == 4
    assert not board.deliberation.hard_review_attempts


def test_practical_review_still_blocks_confirmed_core_defects(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "critique" and role == "tech":
            reply["objections"].extend({
                "option_id": item["id"], "kind": "technical", "severity": "major",
                "reason": "写入会覆盖已保存的记录，核心数据丢失。", "action": "修复覆盖写入。",
                "hard_block_quote": item["approach"],
            } for item in payload["options"])
        if phase == "hard_block_review":
            return {"findings": [{
                "issue_id": item["id"], "verdict": "confirmed", "failure": "current_defect",
                "rationale": "核心保存机制会覆盖记录，必须修复。",
            } for item in payload["issues"]]}
        if phase == "review_revision":
            for finding in reply["findings"]:
                finding.update(verdict="retained", rationale="覆盖写入仍未修复。")
        return reply

    monkeypatch.setattr(models, "mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, practical_review=True, max_calls=150, max_tokens=800_000)
    board = service.store.board(run)
    assert row["status"] == "partial", row["error"]
    assert board.deliberation.negotiation_round <= 1
    assert any(issue.blocking_level == "P0" for issue in board.objections)
    assert not service.can_build(row, board)


def test_optional_duplicate_fusion_does_not_retry_or_replace_originals(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        if phase == "synthesize":
            first, second = payload["options"][:2]
            seed = {**first, "value": "延续首版核心价值", "assumptions": []}
            seed.pop("id")
            return {"fusions": [{
                "parent_option_ids": [first["id"], second["id"]],
                "reason": "试图组合已有方向", "option": seed,
            }]}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr(models, "mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, practical_review=True, max_calls=150, max_tokens=800_000)
    assert row["status"] == "waiting_input", row["error"]
    assert not service.request(run)["payload"]["approval_blocked"]
    assert len(tasks(service, run, "synthesize")) == 1
    assert len(service.store.board(run).options) >= 3
    assert any("合并建议未采用" in item["detail"] for item in service.store.activities(run))


@pytest.mark.parametrize("practical_initial", [True, False])
def test_optional_environment_fact_cannot_become_a_hard_veto(tmp_path, monkeypatch, practical_initial):
    import copy

    from integration.mock import OPTIONS

    def provider(phase, role, payload):
        reply = copy.deepcopy(mock_reply(phase, role, payload))
        if phase == "diverge":
            for seed in reply["options"]:
                seed["assumptions"] = copy.deepcopy(OPTIONS["integration"]["assumptions"])
                for assumption in seed["assumptions"]:
                    assumption["critical"] = False
        if phase == "critique" and role == "devil":
            reply["objections"].extend({
                "option_id": option["id"], "assumption_id": option["assumptions"][0]["id"],
                "kind": "factual", "severity": "major", "reason": "尚未在目标机器确认运行环境。",
                "action": "构建后确认运行环境并记录安装方法。",
            } for option in payload["options"])
        if phase == "signoff" and role == "tech":
            basis = payload["current_assumptions"][0]["id"]
            return {
                "verdict": "block", "reason": "仅因设备环境尚未验证而拒签。",
                "design_quote": payload["allowed_design_quotes"][1],
                "basis_ids": [basis, *[
                    item["id"] for item in payload["objections"]
                    if item["kind"] == "technical" and item["reason"] == "仅因设备环境尚未验证而拒签。"
                ]], "repair": "验证设备环境。",
            }
        if phase == "hard_block_review":
            if practical_initial:
                pytest.fail("仅有非关键假设未验证，不应再次调用模型宣称硬性缺陷。")
            return {"findings": [{
                "issue_id": item["id"], "verdict": "confirmed", "failure": "current_defect",
                "rationale": "模拟旧评审将缺少环境验证误判为缺陷。",
            } for item in payload["issues"]]}
        return reply

    monkeypatch.setattr(models, "mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, practical_review=practical_initial, max_calls=150, max_tokens=800_000,
                     max_negotiation_rounds=1)
    if not practical_initial:
        assert row["status"] == "partial", row["error"]
        original_exploration = len(tasks(service, run, "problem_explore"))
        config = service.config(run).model_copy(update={"practical_review": True})
        service.store.update_budget(run, row["revision"], config, "启用简化评审并恢复旧检查点")
        assert service.can_recheck_practical(row, service.store.board(run), config)
        row = service.execute(run)
        assert len(tasks(service, run, "problem_explore")) == original_exploration

    assert row["status"] == "waiting_input", row["error"]
    assert not service.request(run)["payload"]["approval_blocked"]
    board = service.store.board(run)
    assert board.deliberation.convergence.status in {"CONVERGED", "ADJUDICATED"}
    assert any(issue.kind == "factual" and issue.status == "awaiting_evidence" for issue in board.objections)
    assert not any(issue.blocking_level == "P0" for issue in board.objections)


@pytest.mark.usefixtures("engineering_replies")
@pytest.mark.parametrize("failure_class", ["environment", "scope_expansion", "implementation_detail"])
def test_signoff_validation_concerns_do_not_restart_negotiation(tmp_path, monkeypatch, failure_class):
    import copy

    from integration.mock import OPTIONS

    original = models.mock_reply

    def provider(phase, role, payload):
        reply = copy.deepcopy(original(phase, role, payload))
        if phase == "diverge":
            for seed in reply["options"]:
                seed["assumptions"] = copy.deepcopy(OPTIONS["integration"]["assumptions"])
                for assumption in seed["assumptions"]:
                    assumption["statement"] = "目标浏览器与打印机支持订单页面输出，需在交付时验证。"
                    assumption["verification_plan"] = "构建后检查浏览器预览与打印输出，不影响录入与保存订单。"
        if phase == "signoff" and role == "tech":
            return {
                "verdict": "block", "reason": "打印机现场验证和所有移动浏览器兼容尚未完成。",
                "basis_ids": [payload["current_assumptions"][0]["id"]],
                "design_quote": payload["allowed_design_quotes"][1],
                "repair": "在交付测试中验证浏览器、打印机及操作步骤。",
            }
        if phase == "hard_block_review":
            return {"findings": [{
                "issue_id": item["id"], "verdict": "confirmed", "failure": "current_defect",
                "failure_class": failure_class,
                "rationale": "归入实现和交付验收，不是当前核心逻辑的数据或安全缺陷。",
            } for item in payload["issues"]]}
        return reply

    monkeypatch.setattr(models, "mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, practical_review=True, max_calls=150, max_tokens=800_000)
    kinds = []
    for _ in range(6):
        q = service.request(run)
        if not q:
            break
        assert not q["payload"].get("approval_blocked")
        kinds.append(q["kind"])
        row = service.execute(run, {"request_id": q["id"], "reason": "确认当前设计基线",
                                  "value": {"approve": True, "risk_ack": True,
                                            "snapshot": q["payload"]["snapshot"]}})
    assert kinds == ["proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"]
    assert row["status"] == "completed", row["error"]
    b = service.store.board(run)
    assert b.deliberation.post_build_validation_ids
    assert b.deliberation.reserve_review_count == 0
    assert not b.deliberation.hard_review_attempts
    assert b.deliberation.negotiation_round <= 1
    assert service.can_build(row, b)
    assert any(a.status == "unverified" for o in b.options for a in o.assumptions)

import pytest
from test_funnel_contract import answer, start, to_scope

from integration import models
from integration.mock import mock_reply


@pytest.mark.parametrize("case", ["resolved", "invented", "missing", "open", "new"])
def test_independent_design_recheck(tmp_path, monkeypatch, case):
    def provider(task, role, payload):
        if task == "report_review":
            return {"findings": [{"severity": "重大", "issue": "未明确查询返回内容",
                                  "fix": "明确返回编号与状态"}]}
        if task == "report_recheck":
            assert role == "devil"
            quote = payload["新版设计"]["interfaces"][0]["contract"]
            verdict = {"number": 1, "resolved": case != "open",
                       "quote": "原文并不存在的验证内容" if case == "invented" else quote,
                       "reason": "逐项核对查询接口的返回内容"}
            return {"verdicts": [] if case == "missing" else [verdict],
                    "new_blockers": ["数据缺少校验"] if case == "new" else []}
        return mock_reply(task, role, payload)

    monkeypatch.setattr(models, "mock_reply", provider)
    service, run = start(tmp_path)
    to_scope(service, run)
    result = answer(service, run, choice="accept")
    board = service.store.board(run)
    assert "未明确查询返回内容" in board.technical_report.sections["独立审查与遗留问题"]
    assert "设计修订与复核" in board.technical_report.sections
    assert board.engineering.design_review_pending == (case != "resolved")
    if case == "resolved":
        assert result["stage"] == "plan_confirm", result
    else:
        assert result["stage"] == "design_confirm", result
        assert service.request(run)["payload"]["needs_risk_ack"]


def test_recover_cached_plan_from_approved_design(tmp_path, monkeypatch):
    from assignment1 import funnel, scope_repair

    original = scope_repair.clean_plan

    def fail_once(*args):
        monkeypatch.setattr(scope_repair, "clean_plan", original)
        raise ValueError("任务模块缺失")

    monkeypatch.setattr(scope_repair, "clean_plan", fail_once)
    service, run = start(tmp_path)
    to_scope(service, run)
    row = answer(service, run, choice="accept")
    board = service.store.board(run)
    assert service.can_recover_plan(row, board)
    assert service.execute(run)["stage"] == "plan_confirm"
    after = service.store.board(run)
    assert board.engineering.design_approval == after.engineering.design_approval
    assert not after.outcome and not after.stop_reason
    plan = after.engineering.plan.model_copy(deep=True)
    plan.tasks[0].module_ids = []
    fixed = original(after, plan, service.config(run))
    assert fixed.tasks[0].module_ids
    assert any(r["action"] == "link_module" for r in funnel.state(after).repairs)

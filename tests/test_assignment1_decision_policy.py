import copy

import httpx
import pytest
from assignment1 import decision_policy
from assignment1.convergence import DeliberationController
from assignment1.deliberation import signoffs_pass
from openai import APITimeoutError
from test_assignment1_deliberation import answer
from test_engineering import design

from integration.mock import OPTIONS, mock_reply
from integration.presentation import zh
from integration.reporting import export_markdown
from integration.schemas import ROLES, Frame, RunConfig
from integration.service import Service

IDEA = "我想做一个方便大学生寻找空闲自习室的软件。"


def start(service, *, idea=IDEA, frame=None, **settings):
    run = service.create(idea, RunConfig(workflow_mode="full", **settings), frame)
    return run, service.execute(run)


def tasks(service, run, phase):
    return [entry for entry in service.store.call_log(run) if entry["task"].startswith(f"{phase}:")]


def test_vague_input_reaches_one_recommendation_without_technical_questions(tmp_path):
    service = Service(tmp_path)
    run, row = start(service)
    board = service.store.board(run)
    assert row["status"] == "waiting_input"
    assert service.request(run)["kind"] == "proposal_confirm"
    assert len(board.deliberation.divergence_quality.candidate_ids) >= 3
    assert board.deliberation.frozen_option == board.proposal.option_id
    assert "大学生" in board.proposal.sections["目标用户"]
    assert board.proposal.sections["核心场景"] and board.proposal.sections["验收标准"]
    assert all(item.quote is None and item.inference_reason and item.adjustable
               for item in board.deliberation.problem.scenarios)
    assert signoffs_pass(board)


@pytest.mark.parametrize("kind,reason,action", [
    ("technical", "建议采用 PostgreSQL 管理目录。", "评估数据库维护成本。"),
    ("requirement", "首版应包含线上预约。", "比较预约和仅查询的首版范围。"),
    ("value", "优先提高管理员处理效率。", "比较运营和学生查找体验。"),
])
def test_p1_is_batched_internally_with_cross_role_dedup_and_low_consensus(
    tmp_path, monkeypatch, kind, reason, action,
):
    def provider(phase, role, payload):
        if phase == "requirements_spec":
            return design()
        reply = mock_reply(phase, role, payload)
        if phase == "critique" and role in {"devil", "tech"}:
            reply["objections"].extend({
                "option_id": option["id"], "kind": kind, "severity": "major",
                "reason": ("建议优先采用 PostgreSQL 管理目录。" if role == "devil" and kind == "technical"
                           else reason + ("！" if role == "devil" else " ")), "action": action,
            } for option in payload["options"])
        if phase == "score":
            for assessment in reply["assessments"]:
                if assessment["stance"] != "conditional":
                    assessment["stance"] = "oppose"
        if phase == "signoff" and role == "tech":
            return {"verdict": "accept_with_reservation", "reason": "其他实现也可考虑。"}
        if phase == "signoff" and role == "devil":
            return {"verdict": "dissent", "reason": "保留不同的设计取舍意见。"}
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, min_consensus=1)
    assert row["status"] == "waiting_input"
    assert service.request(run)["kind"] == "proposal_confirm"
    board = service.store.board(run)
    option = next(item for item in board.options if item.id == board.proposal.option_id)
    issue, = [i for i in board.objections if i.option_id == option.id and i.reason == reason]
    assert issue.status == "adjudicated" and issue.blocking_level == "P1"
    assert {issue.author, *issue.contributors} == {"devil", "tech"}
    records = decision_policy.current_decisions(board, option)
    assert len(records) == 2 and records[-1].value["review_roles"] == ["devil"]
    assert issue.decision_id == records[0].id
    assert board.signoffs["devil"].verdict == "dissent"
    assert board.signoffs["tech"].verdict == "accept_with_reservation"
    assert board.deliberation.convergence.status == "ADJUDICATED" and signoffs_pass(board)
    assert board.deliberation.negotiation_round == 1
    report = export_markdown(board, service.config(run), row, service.store.call_log(run))
    reference = zh(f"{option.id}@v{option.version}")
    assert f"内部裁决 · 编排器 · {reference} · {zh(issue.id)}" in report
    assert zh(records[0].reason) in report
    assert answer(service, run, approve=True)["status"] == "waiting_input"
    board = service.store.board(run)
    assert issue.decision_id in board.engineering.requirements.decision_context.decision_ids


def test_explicit_constraint_failure_remains_infeasible(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "feasibility_gate":
            for row in reply["options"]:
                for check in row["checks"]:
                    check.update(result="FAIL", rationale="候选设计无法满足明确的离线约束。")
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, frame=Frame(audience="学生", goal="查询自习室", constraints="必须离线运行"))
    board = service.store.board(run)
    assert row["status"] == "partial" and board.deliberation.convergence.status == "INFEASIBLE"
    assert board.proposal is None and not board.signoffs and not tasks(service, run, "signoff")


def test_local_milestone_edit_reuses_only_reviews_with_matching_dependencies(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        if phase == "revise_feedback_wording":
            return {"sections": {"里程碑": "先完成需求确认，再交付查询原型。"}}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service)
    assert row["status"] == "waiting_input"
    before = service.store.board(run)
    assert answer(service, run, approve=False, feedback_scope="wording", feedback="改写里程碑")[
        "status"
    ] == "waiting_input"
    board = service.store.board(run)
    assert board.review_snapshot_hash != before.review_snapshot_hash
    assert {row.role for row in board.deliberation.review_reuse} == {"tech", "user"}
    for role in ROLES:
        binding = board.deliberation.review_bindings[role]
        assert binding.snapshot == board.review_snapshot_hash and binding.option_version == board.proposal.option_version
    assert len(tasks(service, run, "signoff")) == 6
    assert signoffs_pass(board)
    board.proposal.sections["核心功能"] = "未经审查的新范围"
    option = next(item for item in board.options if item.id == board.proposal.option_id)
    assert DeliberationController(service.config(run)).evaluate(board, option, signed=True).status == "STAGNATED"


def test_discussion_cannot_spend_the_last_validation_calls(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "critique" and role == "devil":
            reply["objections"].extend({
                "option_id": option["id"], "kind": "requirement", "severity": "major",
                "reason": "加入预约功能。", "action": "比较两种范围。",
            } for option in payload["options"])
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    regular, _ = start(service)
    count = len(service.store.call_log(regular))
    limited, row = start(service, max_calls=count - 3)
    board = service.store.board(limited)
    assert row["status"] == "waiting_input" and signoffs_pass(board)
    assert board.deliberation.convergence.status == "ADJUDICATED"
    assert len(tasks(service, limited, "review_revision")) < len(tasks(service, regular, "review_revision"))
    assert len(tasks(service, limited, "signoff")) == 4


def test_genuine_conflict_requires_business_choice(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "problem_definition" and len(payload["sources"]) == 1:
            reply.update(
                question={"question": "首版是提供预约，还是只展示空闲自习室？",
                          "impact": "建议只展示空闲情况，学生可以尽快用起来。",
                          "default": "只展示空闲自习室", "options": ["提供预约", "只展示空闲自习室"]},
                question_conflicts=[{"source_id": "USER-IDEA", "quote": line} for line in
                                    ("首版必须支持预约", "首版不能办理预约")],
            )
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service, idea="帮学生找自习室。首版必须支持预约。首版不能办理预约。")
    assert row["status"] == "waiting_input" and not tasks(service, run, "diverge")
    request = service.request(run)
    item, = request["payload"]["questions"]
    assert request["kind"] == "design_clarify" and item["requires_user_input"]
    assert item["default"] in item["options"] and "建议" in item["impact"]
    row = service.execute(run, {"request_id": request["id"], "reason": "确认首版范围",
                                "value": {"reply": "只展示空闲自习室"}})
    assert row["status"] == "waiting_input" and service.request(run)["kind"] == "proposal_confirm"


def test_confirmed_conditional_spec_reopens_for_evidence_before_design(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        if phase == "requirements_spec":
            return design()
        reply = copy.deepcopy(mock_reply(phase, role, payload))
        if phase == "diverge":
            for option in reply["options"]:
                option["assumptions"] = copy.deepcopy(OPTIONS["integration"]["assumptions"])
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service)
    assert row["status"] == "waiting_input"
    assert answer(service, run, approve=True, risk_ack=True)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "requirements_confirm"
    row = answer(service, run, approve=True)
    board = service.store.board(run)
    assert row["status"] == "partial" and board.deliberation.convergence.status == "CONDITIONAL"
    context = board.engineering.requirements.decision_context
    assert context.execution_status == "conditional" and context.verification_conditions
    assert board.engineering.design is None and not tasks(service, run, "engineering_design")

    calls = service.store.call_log(run)
    assert service.can_reopen_conditional(row, board)
    assert service.execute(run)["status"] == "waiting_input"
    assert service.store.call_log(run) == calls
    request = service.request(run)
    assert request["kind"] == "proposal_confirm"
    issue_id = next(iter(request["payload"]["evidence_targets"]))
    assert answer(
        service, run, action="provide_evidence", issue_id=issue_id, verdict="supported",
        source="平台方已签字的接口授权", excerpt="允许访问公开的空闲状态接口。",
    )["status"] == "waiting_input"
    updated = service.store.board(run)
    assert updated.deliberation.convergence.status == "CONVERGED"
    assert not updated.engineering.requirements_approval
    assert service.request(run)["kind"] == "proposal_confirm"
    assert not tasks(service, run, "engineering_design")

    assert answer(service, run, approve=True)["status"] == "waiting_input"
    assert service.request(run)["kind"] == "requirements_confirm"
    assert service.store.board(run).engineering.requirements.decision_context.execution_status == "ready"
    assert not tasks(service, run, "engineering_design")


@pytest.mark.parametrize("failure", ["malformed", "timeout"])
def test_signoff_failure_does_not_forge_approval_and_can_resume(tmp_path, monkeypatch, failure):
    broken = True

    def provider(phase, role, payload):
        if phase == "signoff" and role == "tech" and broken:
            if failure == "timeout":
                raise APITimeoutError(request=httpx.Request("POST", "https://test.invalid/signoff"))
            return {"verdict": "approve", "reason": "审查", "condition_ids": ["unknown"]}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service)
    assert row["status"] == "failed"
    board = service.store.board(run)
    assert not board.signoffs and not signoffs_pass(board)
    broken = False
    assert service.execute(run)["status"] == "waiting_input"
    board = service.store.board(run)
    assert set(board.signoffs) == set(ROLES) and signoffs_pass(board)
    assert len([entry for entry in tasks(service, run, "signoff")
                if entry["task"].startswith("signoff:pm:")]) == 1


def test_new_hard_evidence_reopens_only_frozen_option(tmp_path, monkeypatch):
    reason = "目录更新会覆盖旧条目。"

    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "critique" and role == "devil":
            reply["objections"].extend({
                "option_id": item["id"], "kind": "technical", "severity": "major",
                "reason": reason, "action": "采用版本校验。",
            } for item in payload["options"] if item["id"] == "OPT-001")
        if phase == "signoff" and role == "devil" and payload["proposal"]["option_id"] == "OPT-001":
            return {"verdict": "block", "reason": reason, "repair": "保留已确认版本。",
                    "design_quote": payload["proposal"]["sections"]["技术方案概要"]}
        if phase == "hard_block_review":
            return {"findings": [{"issue_id": item["id"], "verdict": "confirmed",
                                  "rationale": "当前版本缺少保留已确认条目的处理规则。"}
                                 for item in payload["issues"]]}
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run, row = start(service)
    board = service.store.board(run)
    old, = [item for item in board.deliberation.objection_history if item.reason == reason]
    current = next(item for item in board.objections if item.id == old.id)
    assert old.status == "adjudicated" and current.blocking_level == "P0"
    assert current.status != "adjudicated"
    assert board.deliberation.hard_review_attempts == {"OPT-001": 1}
    assert len(tasks(service, run, "diverge")) == 4
    assert board.proposal is None or board.proposal.option_id != "OPT-001"
    assert row["status"] in {"waiting_input", "partial"}

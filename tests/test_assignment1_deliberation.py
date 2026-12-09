import copy

import pytest
from assignment1 import deliberation, negotiation, traceability
from assignment1.argumentation import move_objection
from assignment1.convergence import DeliberationController
from assignment1.options import Synthesis, fuse

from integration.mock import OPTIONS, mock_reply
from integration.schemas import (
    ROLES,
    Blackboard,
    Deliberation,
    Divergence,
    Frame,
    Objection,
    RunConfig,
)
from integration.service import Service

IDEA = "查找校园开放空间"
FRAME = Frame(audience="学生", goal="减少查找时间", constraints="四周完成原型")


def candidates():
    board = Blackboard(idea=IDEA, frame=FRAME, deliberation=Deliberation())
    replies = {
        role: Divergence.model_validate(mock_reply("diverge", role, {})) for role in ROLES
    }
    deliberation.cluster(replies, board)
    return board


def test_fusion_preserves_both_parents_and_duplicate_sources():
    board = candidates()
    first, second, third = board.options
    assert [item.author for item in board.claims if item.id in first.claim_ids] == ["pm", "user"]
    fused_seed = dict(
        OPTIONS["directory"],
        approach="目录结合登记人工服务单",
        features=["浏览与筛选", "提交人工请求"],
        assumptions=[],
    )
    example = {
        "parent_option_ids": [first.id, third.id], "reason": "查询不到可用空间时进入人工分派。",
        "option": fused_seed,
    }
    fuse(board, Synthesis(fusions=[example]))
    option = board.options[-1]
    assert (first.id, second.id, third.id) == tuple(o.id for o in board.options[:3])
    assert option.parent_versions == {first.id: 1, third.id: 1}
    assert set(first.claim_ids + third.claim_ids) <= set(option.claim_ids)
    assert [a.statement for a in option.assumptions] == [a.statement for a in first.assumptions]
    assert board.deliberation.events[-1].target_ids[1:3] == ["OPT-001@v1", "OPT-003@v1"]
    with pytest.raises(ValueError, match="不能只换标题"):
        fuse(board, Synthesis(fusions=[dict(example, option=dict(fused_seed, title="改名"))]))


def test_pm_cannot_close_major_and_review_has_to_match_current_version():
    board = candidates()
    option = board.options[0]
    issue = Objection(
        id="OBJ-001", author="devil", option_id=option.id, kind="technical", severity="major",
        reason="目录存在同时编辑冲突。", action="提出并发方案。",
    )
    board.objections.append(issue)
    response = negotiation.Responses(responses=[{
        "issue_id": issue.id, "action": "revise", "content": "更新带版本令牌。",
        "rationale": "用检测冲突替代覆盖旧值。",
    }], revision=dict(OPTIONS["directory"], approach="比较版本令牌再更新目录条目。"))
    negotiation.record_responses(board, option, [issue], response)
    with pytest.raises(ValueError, match="独立评审"):
        move_objection(board, issue, option, "resolved", "pm", "同意采用", reviewer="pm")
    negotiation.revise_options(board)
    revised = board.options[0]
    assert revised.version == 2 and board.deliberation.option_history[0].status == "superseded"
    with pytest.raises(ValueError, match="当前复核版本"):
        move_objection(board, issue, option, "resolved", "devil", "已处置", reviewer="devil")
    finding = negotiation.RevisionReview(findings=[{
        "issue_id": issue.id, "verdict": "resolved", "rationale": "版本不一致时拒绝写操作。",
        "revision_quote": "比较版本令牌",
    }])
    negotiation.update_objections(board, revised, [issue], "devil", finding)
    assert issue.status == "resolved"
    assert issue.transitions[-1].option_version == 2
    assert [e.type for e in board.deliberation.events[-3:]] == ["RESPOND", "REVISE", "ACCEPT"]


def start(service, **config):
    run = service.create(IDEA, RunConfig(workflow_mode="full", **config), FRAME)
    return run, service.execute(run)


def answer(service, run, **value):
    request = service.request(run)
    return service.execute(run, {
        "request_id": request["id"], "reason": "核对当前方案记录",
        "value": {"snapshot": request["payload"]["snapshot"], **value},
    })


def test_hard_fail_excludes_highest_score_and_all_fail_finishes(tmp_path, monkeypatch):
    all_fail = False

    def reply(stage, role, payload):
        reply = mock_reply(stage, role, payload)
        if stage == "feasibility_gate":
            for row in reply["options"]:
                if all_fail or row["option_id"] == "OPT-001":
                    row["checks"][0].update(result="FAIL", rationale="设计违反场地访问限制。")
        return reply

    monkeypatch.setattr("integration.models.mock_reply", reply)
    service = Service(tmp_path)
    run, row = start(service)
    assert row["status"] == "waiting_input"
    board = service.store.board(run)
    assert board.proposal.option_id == "OPT-003"
    assert board.options[0].status == "rejected"
    assert not any(a.option_id == "OPT-001" for card in board.scores.values() for a in card.assessments)
    all_fail = True
    run, row = start(service)
    board = service.store.board(run)
    assert row["status"] == "partial" and board.proposal is None
    assert board.deliberation.convergence.status == "INFEASIBLE"
    assert set(board.deliberation.convergence.pending_ids) == {"HC-01", "PG-001"}


def test_conditional_fact_reenters_independent_review_with_stale_snapshot_invalidated(
    tmp_path, monkeypatch,
):
    def reply(stage, role, payload):
        fixture = mock_reply(stage, role, payload)
        if stage == "diverge":
            fixture = copy.deepcopy(fixture)
            for option in fixture["options"]:
                option["assumptions"] = copy.deepcopy(OPTIONS["integration"]["assumptions"])
        return fixture

    monkeypatch.setattr("integration.models.mock_reply", reply)
    service = Service(tmp_path)
    run, row = start(service)
    old = service.request(run)
    assert row["status"] == "waiting_input" and old["payload"]["needs_risk_ack"]
    before = service.store.board(run)
    assert before.deliberation.convergence.status == "CONDITIONAL"
    evidential = next(iter(old["payload"]["evidence_targets"]))
    updated = answer(
        service, run, action="provide_evidence", issue_id=evidential, verdict="supported",
        source="平台方已签字的接口授权", excerpt="允许访问公开的空闲状态接口。",
    )
    assert updated["status"] == "waiting_input"
    board = service.store.board(run)
    issue = next(item for item in board.objections if item.id == evidential)
    assert issue.status == "resolved" and issue.transitions[-1].evidence_ids
    assert board.deliberation.convergence.status == "CONVERGED"
    assert service.request(run)["id"] != old["id"]
    assert board.review_snapshot_hash != before.review_snapshot_hash
    assert issue.transitions[-1].actor != "pm"


@pytest.mark.parametrize(("max_rounds", "expected"), [(1, "BUDGET_EXHAUSTED"), (3, "STAGNATED")])
def test_unproductive_major_issue_stops_with_pending_reference(tmp_path, monkeypatch, max_rounds, expected):
    def reply(stage, role, payload):
        fixture = mock_reply(stage, role, payload)
        if stage == "critique" and role == "devil":
            fixture["objections"] = [{
                "option_id": item["id"], "kind": "technical", "severity": "major",
                "reason": "数据更新覆盖并发操作。", "action": "给出冲突处理规则。",
            } for item in payload["options"]]
        return fixture

    monkeypatch.setattr("integration.models.mock_reply", reply)
    service = Service(tmp_path)
    run, row = start(service, decision_policy=False, max_negotiation_rounds=max_rounds)
    board = service.store.board(run)
    assert row["status"] == "partial"
    verdict = board.deliberation.convergence
    assert verdict.status == expected and board.proposal is None
    pending = next(i for i in board.objections if i.kind == "technical")
    assert pending.id in verdict.pending_ids and pending.status == "retained"


def test_model_budget_exhaustion_survives_proposal_return(tmp_path):
    service = Service(tmp_path)
    run, row = start(service)
    assert row["status"] == "waiting_input"
    before = len(service.store.call_log(run))
    limited, row = start(service, max_calls=before + 1)
    assert row["status"] == "waiting_input"
    row = answer(service, limited, approve=False, feedback="减少维护工作。")
    assert row["status"] == "partial"
    assert len(service.store.call_log(limited)) == before + 1
    assert service.store.board(limited).deliberation.convergence.status == "BUDGET_EXHAUSTED"


def test_requirement_trace_and_stale_signoff_in_full_flow(tmp_path, monkeypatch):
    from test_engineering import design

    def reply(stage, role, payload):
        if stage == "requirements_spec":
            assert payload["已确认设计决策"][0]["status"] == "approved"
            return design()
        return mock_reply(stage, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", reply)
    service = Service(tmp_path)
    run, row = start(service)
    assert row["status"] == "waiting_input"
    board = service.store.board(run)
    option = next(item for item in board.options if item.id == board.proposal.option_id)
    board.proposal.revision += 1
    assert DeliberationController(service.config(run)).evaluate(board, option, signed=True).status == "STAGNATED"
    assert answer(service, run, approve=True)["status"] == "waiting_input"
    board = service.store.board(run)
    decision = traceability.approved_decisions(board)[0]
    trace = board.deliberation.trace
    assert decision.affected_requirement_ids == ["R01"]
    assert trace.links[0].source_ids == [decision.id]
    spec = board.engineering.requirements
    assert spec.requirements[0].acceptance
    traceability.verify_baseline_trace(board)
    trace.links[0].source_ids = ["ADR-INVALID"]
    with pytest.raises(ValueError, match="不存在"):
        traceability.verify_baseline_trace(board)


def test_stalled_major_issue_escalates_to_human_ruling_instead_of_bare_stop(tmp_path, monkeypatch):
    """协商停滞不应裸停 partial；技术类重大异议升级为人工裁决，人接受风险后可继续收敛。"""
    import copy

    from integration import models

    def stubborn(stage, role, payload):
        reply = copy.deepcopy(mock_reply(stage, role, payload))
        if stage == "critique" and role == "devil":
            reply["objections"] = [
                {"option_id": item["id"], "kind": "technical", "severity": "major",
                 "reason": "并发更新会覆盖数据。", "action": "给出冲突处理规则。",
                 "assumption_id": None}
                for item in payload.get("options", [])
            ]
        if stage == "review_revision":
            for finding in reply.get("findings", []):
                finding["verdict"] = "retained"
                finding["evidence_ids"] = []
        return reply

    monkeypatch.setattr(models, "mock_reply", stubborn)
    service = Service(tmp_path)
    run = service.create(IDEA, RunConfig(workflow_mode="full", decision_policy=False, escalate_on_stall=True), FRAME)
    row = service.execute(run)

    # 不再停在 convergence_check 的裸 partial，而是进入人工裁决点。
    assert row["status"] == "waiting_input"
    board = service.store.board(run)
    assert service.request(run)["kind"] == "resolve"
    assert board.deliberation.convergence.status == "HUMAN_REQUIRED"
    escalated = [i for i in board.objections if i.status == "escalated" and i.kind == "technical"]
    assert escalated

    # 人工接受剩余风险后，阻塞解除，可继续到 Proposal 并达成 CONVERGED。
    req = service.request(run)
    row = service.execute(run, {
        "request_id": req["id"], "reason": "人工接受剩余风险",
        "value": {"choice": "接受该剩余风险并按现有冲突处理说明交付。"},
    })
    assert row["status"] == "waiting_input"
    board = service.store.board(run)
    assert board.deliberation.convergence.status == "CONVERGED"
    # decision_gate 只裁决被选中方案的异议；其他候选的 escalated 记录保留用于审计。
    assert not any(i.status == "escalated" and i.option_id == board.proposal.option_id
                   for i in board.objections)

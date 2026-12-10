import pytest

from integration.mock import mock_reply
from integration.schemas import Frame, RunConfig
from integration.service import Service


def run_to_proposal(service, **kwargs):
    identifier = service.create(
        "校园自习空间查询", RunConfig(workflow_mode="full", **kwargs),
        Frame(audience="学生", goal="减少寻找空座的时间", constraints="四周内完成"),
    )
    assert service.execute(identifier)["status"] == "waiting_input"
    assert service.request(identifier)["kind"] == "proposal_confirm"
    return identifier


def return_proposal(service, identifier, **value):
    request = service.request(identifier)
    return service.execute(identifier, {
        "request_id": request["id"], "reason": value["feedback"],
        "value": {"approve": False, "snapshot": request["payload"]["snapshot"], **value},
    })


def test_local_feedback_versions_and_reviews_only_the_selected_candidate(tmp_path, monkeypatch):
    inputs = []

    def provider(stage, role, payload):
        if stage in {"critique", "score"}:
            inputs.append((stage, role, [item["id"] for item in payload["options"]]))
        answer = mock_reply(stage, role, payload)
        if stage == "revise_feedback_option":
            answer["option"]["features"] = ["模型在技术修订中改写的功能"]
        return answer

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    identifier = run_to_proposal(service)
    request = service.request(identifier)
    before = service.store.board(identifier)
    result = return_proposal(
        service, identifier, feedback_scope="technical",
        feedback="现有功能照常使用。后台先批量收集差异再确认发布。",
    )
    assert result["status"] == "waiting_input"
    after = service.store.board(identifier)
    changed = before.proposal.option_id
    old = next(item for item in before.options if item.id == changed)
    new = next(item for item in after.options if item.id == changed)
    assert old.version == 1 and new.version == 2 and new.features == old.features
    assert new.approach != old.approach
    assert [item for item in before.options if item.id != changed] == [
        item for item in after.options if item.id != changed
    ]
    assert [item for item in before.objections if item.option_id != changed] == [
        item for item in after.objections if item.option_id != changed
    ]
    for role, card in before.scores.items():
        assert [item for item in card.assessments if item.option_id != changed] == [
            item for item in after.scores[role].assessments if item.option_id != changed
        ]
    assert before.review_snapshot_hash != after.review_snapshot_hash
    assert service.request(identifier)["id"] != request["id"]
    assert after.deliberation.problem == before.deliberation.problem
    assert after.deliberation.option_history[-1].status == "superseded"
    assert after.deliberation.design_decisions[0].status == "superseded"
    assert all(changed not in (row.left_id, row.right_id) for row in after.deliberation.semantic_relations)
    assert any(changed in (row.left_id, row.right_id) for row in after.deliberation.semantic_history)
    assert any(event.option_version == 2 and any(ref.startswith("DEC-") for ref in event.target_ids)
               for event in after.deliberation.events if event.type == "REVISE")
    assert [(stage, refs) for stage, _, refs in inputs[-8:]] == [
        *[("critique", [changed])] * 4, *[("score", [changed])] * 4,
    ]
    assert sum(row["task"].startswith("diverge:") for row in service.store.call_log(identifier)) == 4


def test_wording_feedback_preserves_candidates_scores_and_design_decision(tmp_path):
    service = Service(tmp_path)
    identifier = run_to_proposal(service)
    before = service.store.board(identifier)
    offset = len(service.store.call_log(identifier))
    assert return_proposal(
        service, identifier, feedback="只调整标题旁的文案，让段落更简洁。",
    )["status"] == "waiting_input"
    after = service.store.board(identifier)
    assert (before.options, before.scores, before.objections, before.deliberation.design_decisions) == (
        after.options, after.scores, after.objections, after.deliberation.design_decisions,
    )
    assert after.proposal.revision == before.proposal.revision + 1
    assert after.proposal.sections != before.proposal.sections
    assert before.review_snapshot_hash != after.review_snapshot_hash
    assert {row["task"].split(":")[0] for row in service.store.call_log(identifier)[offset:]} == {
        "feedback_impact", "revise_feedback_wording", "signoff",
    }


@pytest.mark.parametrize(("scope", "feedback"), [
    ("goal", "缩短校园访客排队预约的时间"), ("scope", "必须离线运行"),
])
def test_goal_and_scope_restart_exploration_with_durable_sources(tmp_path, scope, feedback):
    service = Service(tmp_path)
    identifier = run_to_proposal(service, max_calls=100)
    before = service.store.board(identifier)
    initial_calls = service.store.call_log(identifier)
    result = return_proposal(service, identifier, feedback_scope=scope, feedback=feedback)
    assert result["status"] == "waiting_input"
    after = service.store.board(identifier)
    problem = after.deliberation.problem
    field = problem.goals if scope == "goal" else problem.hard_constraints
    assert any(item.quote == feedback for item in field)
    assert after.deliberation.problem_history == [before.deliberation.problem]
    assert {item.id for item in before.options} <= {item.id for item in after.deliberation.option_history}
    assert after.claims[:len(before.claims)] == before.claims
    assert after.deliberation.events[:len(before.deliberation.events)] == before.deliberation.events
    assert after.deliberation.objection_history == before.objections
    assert {item.id for item in before.options}.isdisjoint({item.id for item in after.options})
    calls = service.store.call_log(identifier)
    assert [row["task"] for row in calls[:len(initial_calls)]] == [row["task"] for row in initial_calls]
    assert sum(row["task"].startswith("problem_explore:") for row in calls) == 8


def test_two_document_returns_share_the_same_model_budget(tmp_path):
    service = Service(tmp_path)
    reference = run_to_proposal(service)
    base = len(service.store.call_log(reference))
    identifier = run_to_proposal(service, max_calls=base + 9)
    assert return_proposal(
        service, identifier, feedback_scope="wording", feedback="统一工程名词。",
    )["status"] == "waiting_input"
    assert len(service.store.call_log(identifier)) == base + 5
    assert return_proposal(
        service, identifier, feedback_scope="wording", feedback="拆分较长的句子。",
    )["status"] == "partial"
    board = service.store.board(identifier)
    assert board.deliberation.convergence.status == "BUDGET_EXHAUSTED"
    assert board.deliberation.problem.version == 1
    assert len(service.store.call_log(identifier)) == base + 9

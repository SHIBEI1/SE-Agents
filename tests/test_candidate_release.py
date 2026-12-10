import pytest
from assignment1.benchmark import CASES

from integration.mock import mock_reply
from integration.schemas import OptionSeed, RunConfig
from integration.service import Service


@pytest.mark.parametrize("scenario", ["viable_a", "all_blocked", "wording_only", "reserve", "reserve_blocked"])
def test_candidate_release_and_stagnation(tmp_path, monkeypatch, scenario):
    scores = set()
    rewrites = 0

    def provider(phase, role, payload):
        nonlocal rewrites
        answer = mock_reply(phase, role, payload)
        if phase == "critique":
            answer["objections"] = [
                {"option_id": item["id"], "kind": "technical", "severity": "major",
                 "reason": "并发写入会互相覆盖。", "action": "证明冲突写入被拒绝。",
                 "hard_block_quote": item["approach"]}
                for item in payload["options"]
                if not (scenario == "viable_a" and item["id"] == "OPT-001")
                and not (scenario == "reserve" and item["id"] != "OPT-001")
            ] if role == "devil" else []
        elif phase == "hard_block_review":
            return {"findings": [{"issue_id": item["id"], "verdict": "confirmed",
                                  "rationale": "当前设计没有保证冲突写入时保存已确认记录。"}
                                 for item in payload["issues"]]}
        elif phase == "score":
            scores.update(item["id"] for item in payload["options"])
        elif phase == "respond" and scenario == "wording_only":
            rewrites += 1
            answer["revision"] = {
                name: value for name, value in payload["option"].items() if name in OptionSeed.model_fields
            }
            answer["revision"]["assumptions"] = [
                {name: item[name] for name in ("statement", "critical", "verification_plan")}
                for item in answer["revision"]["assumptions"]
            ]
            answer["revision"]["approach"] += " 本轮重述同一实现机制。"
            for response in answer["responses"]:
                response.update(action="revise", content="将现有机制改用另一种措辞表述。")
        return answer

    monkeypatch.setattr("integration.models.mock_reply", provider)
    case = CASES["study"]
    service = Service(tmp_path)
    config = RunConfig(workflow_mode="full", max_negotiation_rounds=3,
                       max_review_candidates=1 if scenario in {"reserve", "reserve_blocked"} else 3)
    run = service.create(case.idea, config, case.frame)
    row = service.execute(run)
    board = service.store.board(run)
    blocked = {issue.id for issue in board.objections if issue.kind == "technical" and issue.severity == "major"}
    assert blocked
    status = board.deliberation.candidate_deliberation
    assert blocked <= {ref for item in status.values() for ref in item.blocking_ids}
    if scenario == "viable_a":
        assert row["status"] == "waiting_input"
        assert scores == {"OPT-001"}
        assert board.proposal.option_id == "OPT-001"
        assert status["OPT-001"].scoring_eligible
        assert blocked <= {item.id for item in board.objections if item.status == "retained"}
    elif scenario == "reserve":
        assert row["status"] == "waiting_input", row["error"]
        assert len(board.shortlist) == 2 and board.shortlist[0] == "OPT-001"
        assert scores == {board.shortlist[1]} and board.proposal.option_id == board.shortlist[1]
        assert any(event["stage"] == "review_reserve" for event in service.store.activities(run))
    else:
        assert row["status"] == "partial", row["error"]
        assert not scores
        assert blocked <= set(board.deliberation.convergence.pending_ids)
        assert board.deliberation.convergence.status == "STAGNATED"
        if scenario == "reserve_blocked":
            assert board.deliberation.reserve_review_count == 1
            assert board.deliberation.negotiation_round <= config.max_negotiation_rounds
            assert sum(event["stage"] == "review_reserve"
                       for event in service.store.activities(run)) == 1
        if scenario == "wording_only":
            assert rewrites
            assert board.deliberation.negotiation_round == 2
            assert all(item.stalled_rounds == 2 for item in status.values() if item.blocking_ids)

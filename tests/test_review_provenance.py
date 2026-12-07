import pytest
from assignment1 import negotiation
from assignment1.argumentation import move_objection
from assignment1.options import Synthesis, fuse
from test_assignment1_deliberation import candidates

from integration.mock import OPTIONS
from integration.schemas import Decision, Evidence, Objection, OptionSeed


def objection(option, identifier, *, status="open", kind="technical"):
    return Objection(
        id=identifier, option_id=option.id, option_version=option.version, author="devil",
        severity="major", status=status, kind=kind, reason="并发覆盖未解决。", action="验证冲突写入。",
    )


def review(issues, **fields):
    return negotiation.RevisionReview(findings=[
        {"issue_id": issue.id, "verdict": "resolved", "rationale": "当前设计已处理。", **fields}
        for issue in issues
    ])


def test_revision_addressed_to_another_issue_cannot_close_this_issue():
    board = candidates()
    option = board.options[0]
    addressed = objection(option, "OBJ-001")
    unrelated = objection(option, "OBJ-002")
    unrelated.reason = "导出未保留时区。"
    board.objections = [addressed, unrelated]
    answer = negotiation.Responses(
        responses=[
            {"issue_id": addressed.id, "action": "revise", "content": "拒绝过期版本号写入", "rationale": "检查并发。"},
            {"issue_id": unrelated.id, "action": "accept", "content": "记录导出风险", "rationale": "继续核查。"},
        ],
        revision=dict(OPTIONS["directory"], approach="拒绝过期版本号写入。"),
    )
    negotiation.record_responses(board, option, board.objections, answer)
    negotiation.revise_options(board)
    negotiation.update_objections(board, board.options[0], [unrelated], "devil",
                                  review([unrelated], revision_quote="拒绝过期版本号写入"))
    assert unrelated.status == "retained"


def test_evidence_from_an_unrelated_assumption_is_rejected():
    board = candidates()
    option = next(item for item in board.options if item.assumptions)
    issue = objection(option, "OBJ-001", status="awaiting_review")
    board.objections.append(issue)
    board.evidence.append(Evidence(id="EVD-001", source="场馆管理", excerpt="公开开放时间", judgment="supported"))
    option.assumptions[0].evidence_ids.append("EVD-001")
    with pytest.raises(ValueError, match="证据"):
        negotiation.validate_review(board, [issue], review([issue], evidence_ids=["EVD-001"]))


def test_fusion_contributor_is_ineligible_to_review():
    board = candidates()
    first, _, last = board.options
    fuse(board, Synthesis(fusions=[{
        "parent_option_ids": [first.id, last.id], "reason": "融合目录和人工回复。",
        "option": dict(OPTIONS["directory"], approach="目录结合人工答复队列", features=["浏览", "提交答复单"]),
    }]))
    option = board.options[-1]
    issue = objection(option, "OBJ-001", status="awaiting_review")
    board.objections.append(issue)
    authors = {claim.author for claim in board.claims if claim.id in option.claim_ids}
    assert "devil" in authors
    assert negotiation.reviewer(board, option, issue) not in authors
    with pytest.raises(ValueError, match="独立评审"):
        move_objection(board, issue, option, "resolved", "devil", "核对新版。", reviewer="devil")


def test_review_context_presents_only_current_candidate_ruling_and_keeps_previous_version():
    board = candidates()
    original = board.options[0]
    issue = objection(original, "OBJ-001", status="awaiting_review", kind="requirement")
    board.objections.append(issue)
    board.decisions.append(Decision(
        id="DEC-001", kind="resolve", actor="human", answered_at=1, reason="v1 裁决",
        value={"issue_id": issue.id, "option_id": original.id, "option_version": 1, "choice": "采用在线登记"},
    ))
    issue.decision_id = "DEC-001"
    negotiation.apply_revision(board, original, OptionSeed.model_validate(
        dict(OPTIONS["directory"], approach="人工登记并生成本地收据。")
    ), "使用本地收据", [])
    current = board.options[0]
    board.decisions.append(Decision(
        id="DEC-002", kind="resolve", actor="human", answered_at=2, reason="v2 裁决",
        value={"issue_id": issue.id, "option_id": current.id, "option_version": 2, "choice": "采用人工登记"},
    ))
    issue.decision_id = "DEC-002"
    payload = negotiation.context(board, current, [issue], independent_review=True)
    assert [item["id"] for item in payload["rulings"]] == ["DEC-002"]
    assert board.decisions[0].value["option_version"] == board.deliberation.option_history[0].version == 1

from assignment1 import semantic
from test_assignment1_deliberation import candidates

from integration.schemas import Blackboard


def test_exact_duplicate_keeps_its_only_validation_plan_after_merging():
    board = candidates()
    first = board.options[0]
    first.validation_plan = None
    duplicate = first.model_copy(update={
        "id": "OPT-010",
        "validation_plan": "用三份脱敏名单回放导入并逐项核对异常报告。",
    }, deep=True)
    board.options = [first, duplicate]

    class NoModel:
        def run(self, *_args):
            raise AssertionError("完全相同的候选可在本地确认。")

    semantic.classify(board, NoModel())
    restored = Blackboard.model_validate_json(board.model_dump_json())
    first, duplicate = restored.options
    assert duplicate.status == "merged"
    assert duplicate.merged_into == first.id
    assert first.validation_plan == "用三份脱敏名单回放导入并逐项核对异常报告。"


def test_exact_duplicates_are_collapsed_before_model_pairs_are_batched():
    board = candidates()
    seed = board.options[0]
    board.options = [
        seed.model_copy(update={
            "id": f"OPT-{i:03}", "approach": seed.approach if i < 4 else f"独立机制 {i}",
        }, deep=True) for i in range(1, 10)
    ]
    requests = []

    class Model:
        def run(self, phase, role, payload, schema, validate):
            requests.append(payload)
            assert phase == "semantic_cluster"
            reply = schema(relations=[
                {"left_id": left, "right_id": right, "relationship": "DISTINCT",
                 "rationale": "候选机制不同。"} for left, right in payload["pairs"]
            ])
            validate(reply)
            return reply

    semantic.classify(board, Model())
    assert len(requests) == 1
    assert len(requests[0]["pairs"]) == 21
    assert set(requests[0]["options"]).isdisjoint({"OPT-002", "OPT-003"})
    assert all("id" not in item for item in requests[0]["options"].values())


def test_repeated_merge_cannot_hide_distinct_exploration_choices():
    board = candidates()
    seed = board.options[0]
    board.options = [seed, *[
        seed.model_copy(update={"id": ref, "exploration_choices": {"DIM-001": choice}}, deep=True)
        for ref, choice in (("OPT-010", "CHOICE-A"), ("OPT-011", "CHOICE-B"))
    ]]

    class NoModel:
        def run(self, *_args):
            raise AssertionError("这三个候选的功能文本相同，差异来自显式选项。")

    semantic.classify(board, NoModel())
    semantic.classify(board, NoModel())
    assert board.options[1].merged_into == seed.id
    assert board.options[2].status == "active"
    assert seed.exploration_choices != board.options[2].exploration_choices

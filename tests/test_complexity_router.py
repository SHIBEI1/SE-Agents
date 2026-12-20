from collections import Counter

import pytest
from assignment1 import funnel, traceability
from assignment1.complexity_router import classify_complexity, route

from integration.planning import validate_plan
from integration.schemas import Blackboard, RunConfig
from integration.service import Service


@pytest.mark.parametrize("idea,tier", [
    ("四则运算", "direct"), ("个人待办事项", "direct"),
    ("带本地持久化的待办", "modular"), ("多角色并发编辑", "deliberate"),
    ("通过外部接口同步待办", "deliberate"),
    ("待办必须离线、禁止登录、不能导出", "deliberate"),
])
def test_router(idea, tier):
    board = Blackboard(idea=idea)
    assert classify_complexity(board)[0] == tier
    assert route(board, "modular")[0] == "modular"


def measure(root, tier):
    s = Service(root)
    run = s.create("开发一个四则运算计算器", RunConfig(
        workflow_mode="full", human_funnel=True, deliberation_tier=tier))
    row = s.execute(run)
    gates = []
    for _ in range(10):
        req = s.request(run)
        if not req:
            break
        kind, p = req["kind"], req["payload"]
        gates.append(kind)
        if kind == "funnel_directions":
            value = {"option_ids": p["recommended_ids"]}
        elif kind == "select":
            value = {"option_id": p["recommended_id"]}
        elif kind == "funnel_tradeoff":
            value = {"choice": "accept"}
        else:
            value = {"snapshot": p["snapshot"], "approve": True}
        row = s.execute(run, {"request_id": req["id"], "reason": "离线模拟确认", "value": value})
    board = s.store.board(run)
    calls = s.store.call_log(run)
    print(tier, len(calls), gates, Counter(c["task"].split(":")[0] for c in calls))
    assert row["status"] == "completed", (row, board.stop_reason)
    assert board.deliberation.selected_tier == tier
    if tier != "deliberate":
        assert {"funnel_tradeoff", "requirements_confirm"} <= set(gates)
    funnel.validate_spec(board, board.engineering.design)
    traceability.verify_delivery(board, with_plan=True)
    validate_plan(board.engineering.plan, board.engineering.design)
    return len(calls)


def test_full_chain(tmp_path):
    direct = measure(tmp_path / "d", "direct")
    full = measure(tmp_path / "f", "deliberate")
    assert direct * 2 <= full


def test_modular(tmp_path):
    measure(tmp_path, "modular")

"""人工引导漏斗：三轮人工决策 + 范围单调收缩。

漏斗设计（对应老师要求「加入人工干预」）：
- 第一轮 shortlist：人工筛选产品方向，N -> 1-3。
- 第二轮 select：人工确认最终方案（AI 推荐为默认），2-3 -> 1。
- 第三轮 decision_gate：人工确认关键设计取舍，冻结首版范围。
已确认的范围记录在 FunnelState，后续讨论不得自动推翻。
默认关闭（human_funnel=False），不改变既有自主入口/自动收敛语义。
"""
from __future__ import annotations

from integration.schemas import RunConfig
from integration.service import Service

IDEA = "查找校园开放自习空间，减少白跑"
FRAME = None

REASON = "漏斗演示：采纳 AI 推荐，聚焦已选方向。"


def _auto_answer(request: dict) -> dict:
    kind, payload = request["kind"], request["payload"]
    if kind == "funnel_directions":
        picks = payload.get("recommended_ids") or [item["id"] for item in payload["options"][:2]]
        value = {"option_ids": picks[:3], "keep_recommended": True}
    elif kind == "select":
        value = {"option_id": payload["recommended_id"]}
    elif kind == "funnel_tradeoff":
        value = {"choice": "accept"}
    elif kind in {"proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"}:
        value = {"approve": True, "snapshot": payload["snapshot"]}
        if payload.get("needs_risk_ack"):
            value["risk_ack"] = True
    elif kind == "resolve":
        value = {"choice": "采纳演示偏好"} if payload["issue"]["kind"] == "value" else {"verdict": "defer"}
    elif kind in {"design_clarify", "project_clarify", "project_review_clarify"}:
        value = {"reply": "按课程原型范围处理，技术细节你决定。"}
    elif kind == "frame":
        value = {
            "audience": "在校学生", "goal": "减少查找开放空间的时间",
            "constraints": "六周课程项目",
        }
    else:
        raise AssertionError(f"未预期的请求类型：{kind}（payload keys={list(payload)}）")
    return {"request_id": request["id"], "value": value, "reason": REASON}


def _run_funnel(tmp_path, *, funnel: bool):
    service = Service(tmp_path)
    config = RunConfig(workflow_mode="full", mode="mock", human_funnel=funnel)
    run = service.create(IDEA, config, FRAME)
    kinds: list[str] = []
    row = service.execute(run)
    for _ in range(30):
        request = service.request(run)
        if not request:
            break
        kinds.append(request["kind"])
        row = service.execute(run, _auto_answer(request))
    board = service.store.board(run)
    return service, run, row, board, kinds


def test_funnel_triggers_three_human_decisions(tmp_path):
    service, run, row, board, kinds = _run_funnel(tmp_path, funnel=True)
    # 三轮漏斗人工节点都必须真实触发。
    assert "funnel_directions" in kinds, f"缺少第一轮方向筛选：{kinds}"
    assert "select" in kinds, f"缺少第二轮方案选择：{kinds}"
    assert "funnel_tradeoff" in kinds, f"缺少第三轮取舍确认：{kinds}"
    # 漏斗状态记录到黑板。
    funnel = board.deliberation.funnel_state
    assert funnel is not None
    assert funnel.round == 3
    assert funnel.active_candidates, "至少保留一个方向"
    assert funnel.locked_decisions, "至少锁定一条已确认决策"
    assert len(funnel.decision_refs) >= 2, "方向与取舍都要有决策记录引用"


def test_funnel_active_candidates_monotonic_shrink(tmp_path):
    service, run, row, board, kinds = _run_funnel(tmp_path, funnel=True)
    funnel = board.deliberation.funnel_state
    # 被淘汰的候选不得与保留候选重叠（范围单调收缩）。
    assert not (set(funnel.active_candidates) & set(funnel.eliminated_candidates))
    # 选定方案必须来自保留方向。
    select = next(d for d in reversed(board.decisions) if d.kind == "select")
    assert select.value["option_id"] in funnel.active_candidates


def test_funnel_disabled_keeps_legacy_behavior(tmp_path):
    service, run, row, board, kinds = _run_funnel(tmp_path, funnel=False)
    # 关闭漏斗时，不出现任何漏斗专属人工节点。
    assert "funnel_directions" not in kinds
    assert "funnel_tradeoff" not in kinds
    assert board.deliberation.funnel_state is None

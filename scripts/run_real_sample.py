"""真实模型端到端样例：验证「确定方案 -> 生成设计规格」不再卡住。

编织一个"演示决策者"，对 full 流程里的所有人工请求自动应答，
一路 approving 到生成设计规格与需求规格。仅用于真实验证，非生产交互逻辑。

运行（在 task1-delib 目录）：
    DEEPSEEK_API_KEY=<key> DEEPSEEK_MODEL=deepseek-flash \
        .venv/Scripts/python.exe scripts/run_real_sample.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from integration.models import configured_model  # noqa: E402
from integration.service import Service  # noqa: E402

load_dotenv(ROOT / ".env", encoding="utf-8-sig")

DATA_DIR = ROOT / "data"
IDEA_FILE = DATA_DIR / "real_idea_campus.txt"

REASON = "真实样例自动演示决策：采纳当前推荐方案并继续生成设计规格。"


def auto_answer(request: dict) -> dict:
    """根据请求类型构造一个合规的演示回答。"""
    kind = request["kind"]
    payload = request["payload"]

    if kind in {"proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"}:
        if payload.get("approval_blocked"):
            # 签署未通过 -> 退回修改而不是硬 approve（校验会拒绝硬 approve）
            value = {
                "approve": False,
                "snapshot": payload["snapshot"],
                "feedback": "请补充关键异议的证据与处置后再提交。",
            }
        else:
            value = {"approve": True, "snapshot": payload["snapshot"]}
            if payload.get("needs_risk_ack"):
                value["risk_ack"] = True
        return value

    if kind == "resolve":
        if payload["issue"]["kind"] == "value":
            return {"choice": "优先快速验证查询价值，接受人工更新的维护成本。"}
        return {"verdict": "defer"}

    if kind == "select":
        rankings = payload["rankings"]
        if not rankings:
            raise RuntimeError("select 请求没有可选候选。")
        best = max(rankings, key=lambda r: r.get("score", r.get("total", 0)))
        return {"option_id": best["option_id"]}

    if kind == "shortlist":
        options = payload["options"][:3]
        return {"option_ids": [item["id"] for item in options]}

    if kind == "funnel_directions":
        # 漏斗第一轮：采纳 AI 推荐方向（演示决策者不推翻推荐）。
        picks = payload.get("recommended_ids") or [item["id"] for item in payload["options"][:2]]
        return {"option_ids": picks[:3], "keep_recommended": True}

    if kind == "funnel_tradeoff":
        # 漏斗第三轮：采纳推荐，冻结范围。
        return {"choice": "accept"}

    if kind in {"design_clarify", "project_clarify", "project_review_clarify"}:
        return {"reply": "按课程原型范围处理，你决定具体技术细节。"}

    if kind == "frame":
        return payload.get("frame") or {
            "audience": "在校大学生",
            "goal": "减少查找开放自习空间的时间",
            "constraints": "六周课程项目，使用公开或授权数据验证原型。",
        }

    raise RuntimeError(f"真实样例遇到未知人工请求类型：{kind}（payload keys={list(payload)}）")


def main() -> None:
    if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        raise SystemExit("请先设置 DEEPSEEK_API_KEY（或用 MODEL_* 通用接口三件套）。")

    config = configured_model().model_copy(update={
        "workflow_mode": "full",
        "max_parallel_tasks": 2,
        "chat_mode": True,
        "max_calls": 100,
        "max_tokens": 800_000,
        "max_output_tokens": 8192,
        "autonomous_intake": True,
    })

    service = Service(DATA_DIR)
    idea = IDEA_FILE.read_text(encoding="utf-8-sig")
    run_id = service.create(idea, config)
    print(f"[真实样例] 已创建任务 run_id={run_id}", flush=True)

    started = time.time()
    row = service.execute(run_id)
    steps = 0

    while True:
        steps += 1
        request = service.request(run_id)
        row = service.store.run(run_id)
        status = row["status"]
        stage = row["stage"]
        elapsed = int(time.time() - started)
        print(
            f"[{steps:02d}] t+{elapsed}s status={status} stage={stage} "
            + (f"request={request['kind']}" if request else ""),
            flush=True,
        )

        if request is None:
            # 没有待答请求：可能是完成、预算停机或失败
            if status in {"complete", "partial", "failed", "cancelled"}:
                break
            # 预算停机：尝试自动放宽一次继续
            board = service.store.board(run_id)
            pause = service.resumable_pause(row, board, config)
            if pause:
                print(f"     检测到预算停机 pause={pause.model_dump()}，自动放宽上限继续。", flush=True)
                try:
                    _, maximum = service.resume_bounds(pause, config)
                    new_limit = maximum if maximum else 2_000_000
                    config, _note = service.extend_budget(pause, config, new_limit)
                except Exception as exc:  # noqa: BLE001
                    print(f"     无法放宽：{exc}", flush=True)
                    break
                row = service.execute(run_id, budget_revision=row["revision"])
                continue
            break

        value = auto_answer(request)
        answer = {
            "request_id": request["id"],
            "value": value,
            "reason": REASON,
        }
        print(f"     -> 自动应答 {request['kind']}: {json.dumps(value, ensure_ascii=False)[:160]}", flush=True)
        # 真实模式不接受 demo=True（仅模拟模式可用），直接以人工身份提交。
        row = service.execute(run_id, answer=answer)

    # 结束状态汇总
    row = service.store.run(run_id)
    board = service.store.board(run_id)
    print("\n===== 真实样例结果 =====", flush=True)
    print(f"run_id       = {run_id}", flush=True)
    print(f"status       = {row['status']}", flush=True)
    print(f"stage        = {row['stage']}", flush=True)
    print(f"outcome      = {board.outcome}", flush=True)
    print(f"stop_reason  = {board.stop_reason}", flush=True)
    print(f"设计规格     = {'已生成' if board.engineering else '未生成'}", flush=True)
    print(f"需求规格     = {'已生成' if board.engineering and board.engineering.requirements else '未生成'}", flush=True)
    print(f"用时         = {int(time.time() - started)}s", flush=True)
    print(f"\n导出命令：.venv/Scripts/python.exe -m integration.cli export {run_id} --format markdown", flush=True)


if __name__ == "__main__":
    main()

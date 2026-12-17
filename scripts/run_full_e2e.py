"""真实模型贯通全链路：跑通人工漏斗三轮 + 设计规格 + 需求规格 + 任务编排。

在 homework1 基线上编织一个"演示决策者"，对 full 流程里的所有人工请求自动应答，
一路采纳推荐到需求规格与任务计划，验证分支自述的最大遗留（真实模型未贯通第三轮与设计交付）。

运行（在 homework1-dev 目录）：
    DEEPSEEK_API_KEY=<key> DEEPSEEK_MODEL=deepseek-chat \
        .venv/Scripts/python.exe -X utf8 scripts/run_full_e2e.py

仅用于真实验证，非生产交互逻辑。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "assignment-1", ROOT / "assignment-2/src", ROOT / "assignment-3"):
    sys.path.insert(0, str(folder))

from dotenv import load_dotenv  # noqa: E402

from integration.models import configured_model  # noqa: E402
from integration.service import Service  # noqa: E402

load_dotenv(ROOT / ".env", encoding="utf-8-sig")

DATA_DIR = ROOT / "data" / "full_e2e"
IDEA = (
    "做一个校园自习空间查询系统，帮助学生出发前查找开放空间，减少白跑。"
    "首版只用公开或授权的数据。"
)
REASON = "真实贯通验证：采纳当前推荐并确认全部人工决策，继续到设计规格与任务编排。"

# 同一确认请求可能被"核对假设->补证"循环多次访问，用计数决定本轮应答。
_VISITS: dict[str, int] = {}


def auto_answer(request: dict) -> dict:
    kind = request["kind"]
    payload = request["payload"]

    if kind in {"proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"}:
        visit = _VISITS.get(kind, 0) + 1
        _VISITS[kind] = visit
        # 第一轮：有可核对假设 -> 进入逐条核对流程
        if visit == 1 and payload.get("review_count"):
            return {"action": "review_assumptions", "snapshot": payload["snapshot"]}
        if payload.get("approval_blocked"):
            if kind == "proposal_confirm" and payload.get("scope_frozen") and payload.get("evidence_targets"):
                ids = list(payload["evidence_targets"])[:2]
                return {
                    "action": "provide_evidence",
                    "snapshot": payload["snapshot"],
                    "issue_ids": ids,
                    "verdict": "supported",
                    "source": "校方公开自习空间开放时间页面 https://open.example.edu.cn/rooms（课程演示数据源）",
                    "excerpt": "试点空间开放时间由校方公开页面发布，字段含开放时段与更新时间，可作为首版静态数据源；验收阶段核实现场一致性。",
                }
            return {
                "approve": False,
                "snapshot": payload["snapshot"],
                "feedback": "请补充关键异议的证据与处置后再提交。",
            }
        value = {"approve": True, "snapshot": payload["snapshot"]}
        if payload.get("needs_risk_ack"):
            value["risk_ack"] = True
        return value

    if kind == "funnel_directions":
        picks = payload.get("recommended_ids") or [item["id"] for item in payload["options"][:2]]
        value = {
            "option_ids": picks[:3],
            "keep_recommended": True,
            "preferences": "优先降低查找成本，首版只做信息查询与维护，不做实时占用检测和在线预约。",
            "excluded_features": ["实时座位占用检测", "在线预约", "导航路线规划", "支付"],
        }
        return value

    if kind == "select":
        rankings = payload["rankings"]
        if not rankings:
            raise RuntimeError("select 无可选候选")
        recommended = payload.get("recommended_id")
        chosen = recommended if recommended in [r["option_id"] for r in rankings] else max(
            rankings, key=lambda r: r.get("score") or r.get("total") or 0
        )["option_id"]
        value = {"option_id": chosen}
        if payload.get("round") == 2 and payload.get("rankings"):
            pass
        return value

    if kind == "funnel_tradeoff":
        return {"choice": "accept"}

    if kind == "funnel_assumption":
        value = {
            "action": "confirm",
            "ref": payload["ref"],
            "snapshot": payload["snapshot"],
        }
        if payload.get("needs_evidence"):
            value["source"] = "课程项目约定与公开校园信息"
            value["excerpt"] = "首版仅使用公开或已授权的数据验证原型。"
        return value

    if kind == "funnel_reopen":
        return {"approve": True}

    if kind == "condition_attest":
        # 演示决策者以书面授权口径逐条确认待验证条件（门禁仍由独立复核关闭）。
        return {
            "snapshot": payload["snapshot"],
            "confirmor": "课程验收教师（演示书面确认）",
            "conditions": [
                {
                    "ref": ref,
                    "verdict": "supported",
                    "source": "校方书面授权说明（课程演示）",
                    "excerpt": "校方同意首版使用其公开自习空间开放时间信息验证原型，数据以试点页面为准。",
                }
                for ref in payload["conditions"]
            ],
        }

    if kind == "resolve":
        if payload["issue"]["kind"] == "value":
            return {"choice": "优先快速验证查询价值，接受人工更新的维护成本。"}
        return {"verdict": "defer"}

    if kind in {"design_clarify", "project_clarify", "project_review_clarify"}:
        return {"reply": "按课程原型范围处理，你决定具体技术细节。"}

    if kind == "frame":
        return payload.get("frame") or {
            "audience": "在校大学生",
            "goal": "减少查找开放自习空间的时间",
            "constraints": "六周课程项目，使用公开或授权数据验证原型。",
        }

    if kind == "shortlist":
        return {"option_ids": [item["id"] for item in payload["options"][:3]]}

    raise RuntimeError(f"未知人工请求 {kind}（payload keys={list(payload)}）")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", help="续跑已有 run_id")
    args = parser.parse_args()

    if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        raise SystemExit("请先设置 DEEPSEEK_API_KEY")

    config = configured_model().model_copy(update={
        "workflow_mode": "full",
        "human_funnel": True,
        "autonomous_intake": True,
        "condition_attestation": True,
        "max_parallel_tasks": 2,
        "chat_mode": False,
        "max_calls": 200,
        "max_tokens": 3_000_000,
        "max_output_tokens": 8192,
        "auto_expand_budget": True,
    })

    service = Service(DATA_DIR)
    if args.resume:
        run_id = args.resume
        saved = service.config(run_id)
        config = saved  # 续跑沿用原配置，不再改预算
        # 续跑时假设核对已完成，跳过 review 分支，直接补证/批准
        _VISITS["proposal_confirm"] = 2
        print(f"[贯通] 续跑 run_id={run_id} mode={config.mode}", flush=True)
    else:
        run_id = service.create(IDEA, config)
        print(f"[贯通] 新建 run_id={run_id} mode={config.mode}", flush=True)

    started = time.time()
    if not args.resume:
        row = service.execute(run_id)
    steps = 0
    seen_kinds: dict[str, int] = {}

    while steps < 400:
        steps += 1
        request = service.request(run_id)
        row = service.store.run(run_id)
        status, stage = row["status"], row["stage"]
        elapsed = int(time.time() - started)
        print(
            f"[{steps:03d}] t+{elapsed}s status={status} stage={stage} "
            + (f"request={request['kind']}" if request else "(无待答请求)"),
            flush=True,
        )

        if request is None:
            if status in {"complete", "partial", "failed", "cancelled"}:
                break
            board = service.store.board(run_id)
            pause = service.resumable_pause(row, board, config)
            if pause:
                try:
                    _, maximum = service.resume_bounds(pause, config)
                    new_limit = maximum if maximum else 6_000_000
                    config, _note = service.extend_budget(pause, config, new_limit)
                    print(f"     预算停机，自动放宽到 {new_limit}", flush=True)
                    row = service.execute(run_id, budget_revision=row["revision"])
                    continue
                except Exception as exc:  # noqa: BLE001
                    print(f"     无法放宽：{exc}", flush=True)
            break

        kind = request["kind"]
        seen_kinds[kind] = seen_kinds.get(kind, 0) + 1
        try:
            value = auto_answer(request)
        except Exception as exc:  # noqa: BLE001
            print(f"     !! 应答构造失败 {kind}: {exc}", flush=True)
            break
        answer = {"request_id": request["id"], "value": value, "reason": REASON}
        print(f"     -> {kind}: {json.dumps(value, ensure_ascii=False)[:140]}", flush=True)
        try:
            row = service.execute(run_id, answer=answer)
        except Exception as exc:  # noqa: BLE001
            print(f"     !! 提交失败 {kind}: {type(exc).__name__}: {str(exc)[:300]}", flush=True)
            break

    row = service.store.run(run_id)
    board = service.store.board(run_id)
    calls = service.store.call_log(run_id)
    print("\n===== 真实贯通结果 =====", flush=True)
    print(f"run_id      = {run_id}", flush=True)
    print(f"status      = {row['status']}", flush=True)
    print(f"stage       = {row['stage']}", flush=True)
    print(f"outcome     = {board.outcome}", flush=True)
    print(f"stop_reason = {board.stop_reason}", flush=True)
    print(f"设计规格    = {'已生成' if board.engineering and board.engineering.design else '未生成'}", flush=True)
    print(f"需求规格    = {'已生成' if board.engineering and board.engineering.requirements else '未生成'}", flush=True)
    print(f"任务计划    = {'已生成' if board.engineering and board.engineering.plan else '未生成'}", flush=True)
    print(f"模型调用    = {len(calls)} 次", flush=True)
    print(f"人工请求统计 = {seen_kinds}", flush=True)
    print(f"用时        = {int(time.time() - started)}s", flush=True)
    bad = [c for c in calls if c["status"] != "ok"]
    if bad:
        print(f"非 ok 调用 {len(bad)} 次：", flush=True)
        for c in bad[:10]:
            print(f"  {c['task'].split(':')[0]} {c['status']} {str(c.get('diagnostic'))[:200]}", flush=True)


if __name__ == "__main__":
    main()

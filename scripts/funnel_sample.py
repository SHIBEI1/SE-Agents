"""Run a bounded campus example. Only synthetic inputs; no project documents."""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT / "assignment-1", ROOT / "assignment-2/src", ROOT / "assignment-3"):
    sys.path.insert(0, str(folder))

from assignment1.chat import question_text  # noqa: E402

from integration.models import configured_model  # noqa: E402
from integration.schemas import RunConfig  # noqa: E402
from integration.service import Service  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-env", type=Path)
    parser.add_argument("--resume")
    args = parser.parse_args()
    config = RunConfig()
    if args.real_env:
        load_dotenv(args.real_env, encoding="utf-8-sig")
        config = configured_model()
        if config.mode != "deepseek":
            raise ValueError("此样例仅使用已配置的 DeepSeek 服务")
    service = Service(ROOT / "data" / "funnel_sample")
    config = config.model_copy(
        update={
            "workflow_mode": "full",
            "human_funnel": True,
            "autonomous_intake": True,
            "max_tokens": 150_000,
            "max_calls": 48,
            "max_seconds": 900,
            "max_output_tokens": 4096,
            "max_negotiation_rounds": 1,
            "max_score_rounds": 1,
            "auto_expand_budget": False,
        }
    )
    idea = "做一个校园自习空间查询系统，帮助学生出发前查找开放空间，减少白跑。首版只用公开或授权的数据。"
    run = args.resume or service.create(idea, config)
    if args.resume:
        saved = service.config(run)
        if (
            saved.mode != config.mode
            or saved.max_calls is None or saved.max_calls > 48
            or saved.max_tokens is None or saved.max_tokens > 150_000
            or saved.max_seconds is None or saved.max_seconds > 900
            or saved.auto_expand_budget is not False
        ):
            raise ValueError("只允许继续同预算样例")
    print(config.mode, run, flush=True)
    row = service.execute(run)
    transcript = []
    for _ in range(10):
        req = service.request(run)
        calls = service.store.call_log(run)
        print(row["status"], row["stage"], len(calls), row["error"] or "", flush=True)
        if not req:
            break
        kind, p = req["kind"], req["payload"]
        print(kind, flush=True)
        if kind == "funnel_directions":
            value = {
                "option_ids": p["recommended_ids"],
                "preferences": "降低查找成本",
                "excluded_features": ["在线预约"],
            }
        elif kind == "select":
            value = {"option_id": p["recommended_id"]}
        elif kind == "funnel_tradeoff":
            value = {"choice": "accept"}
        elif kind.endswith("_confirm") and not p.get("approval_blocked"):
            value = {"approve": True, "snapshot": p["snapshot"], "risk_ack": True}
        else:
            break
        transcript.append(
            question_text(req) + "\n\n用户提交 \n\n" + json.dumps(value, ensure_ascii=False)
        )
        row = service.execute(
            run, {"request_id": req["id"], "value": value, "reason": "校园示例按推荐执行"}
        )
    board = service.store.board(run)
    print(board.stop_reason)
    print(service.store.stage_metrics(run))
    if board.engineering.design:
        print(board.engineering.design.title, len(board.engineering.schedule_rows))
    for call in calls:
        if call["status"] != "ok":
            print(call["task"].split(":")[0], call["status"], call["diagnostic"])
    report = ROOT / "data" / f"{run}.md"
    report.write_text("\n\n".join(transcript), encoding="utf-8")


if __name__ == "__main__":
    main()

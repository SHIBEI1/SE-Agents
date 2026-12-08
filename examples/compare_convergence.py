"""Measure first recommendation for the same cases in two checkouts."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--provider", choices=["mock", "configured"], default="mock")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    root = args.checkout.resolve()
    sys.path[:0] = [str(root), str(root / "assignment-1"), str(root / "assignment-3")]

    from assignment1.deliberation import rankings
    from dotenv import load_dotenv

    from integration import models
    from integration.mock import mock_reply
    from integration.schemas import Frame, RunConfig
    from integration.service import Service

    args.output.mkdir(parents=True, exist_ok=True)
    if args.env_file:
        load_dotenv(args.env_file)
    service = Service(args.output / "runs")
    cases = ["vague", "technical", "scope", "hard", "value"] if args.provider == "mock" else ["vague"]
    idea = "我想做一个方便大学生寻找空闲自习室的软件。"
    rows = []
    for case in cases:
        def provider(phase, role, payload):
            reply = mock_reply(phase, role, payload)
            if phase == "critique" and case in {"technical", "scope", "value"} and role == "devil":
                kind, reason = {
                    "technical": ("technical", "换用另一种数据库更容易维护。"),
                    "scope": ("requirement", "首版也应该支持预约。"),
                    "value": ("value", "首版应该先降低运营成本。"),
                }[case]
                reply["objections"].extend({
                    "option_id": option["id"], "kind": kind, "severity": "major",
                    "reason": reason, "action": "在保留核心目标的前提下比较替代做法。",
                } for option in payload["options"])
            if phase == "feasibility_gate" and case == "hard":
                for option in reply["options"]:
                    for check in option["checks"]:
                        check.update(result="FAIL", rationale="当前处理机制需要联网，无法满足离线要求。")
            return reply

        settings = {
            "workflow_mode": "full", "autonomous_intake": True, "escalate_on_stall": True,
            "max_calls": 48, "max_tokens": 160_000, "max_seconds": 240,
        }
        if args.provider == "mock":
            models.mock_reply = provider
            config = RunConfig(**settings)
        else:
            config = models.configured_model().model_copy(update=settings)
        frame = Frame(audience="大学生", goal="查询空闲自习室", constraints="必须离线运行") if case == "hard" else None
        identifier = service.create(idea, config, frame)
        try:
            outcome = service.execute(identifier)
        except (ValueError, RuntimeError):
            outcome = service.store.run(identifier)
            if outcome["status"] != "failed":
                raise
        board = service.store.board(identifier)
        calls = service.store.call_log(identifier)
        request = service.request(identifier)
        request_kind = request["kind"] if request else None
        verdict = board.deliberation.convergence
        signoffs = [item for item in calls if item["task"].startswith("signoff:")]
        recommended = bool(board.proposal and request_kind == "proposal_confirm"
                           and not request["payload"].get("approval_blocked"))
        score = next((row["score"] for row in rankings(board, config.weights)
                      if board.proposal and row["option_id"] == board.proposal.option_id), None)
        rows.append({
            "case": case,
            "provider": config.model if args.provider == "configured" else "mock",
            "run_id": identifier, "run_status": outcome["status"], "last_stage": outcome["stage"],
            "diagnostic": outcome["error"] or board.stop_reason,
            "result": verdict.status if verdict else None,
            "first_signoff_pass": recommended and len(signoffs) == 4
            and all(item["status"] == "ok" for item in signoffs),
            "recommendation": recommended, "human_prompts": int(bool(request)),
            "human_before_recommendation": int(bool(request) and not recommended),
            "technical_questions": int(request_kind in {"resolve", "design_clarify"}
                                       and case in {"vague", "technical"}),
            "routine_dispute_escalations": int(
                case in {"technical", "scope", "value"}
                and (request_kind == "resolve" or (verdict is not None and verdict.status == "HUMAN_REQUIRED"))
            ),
            "negotiation_rounds": board.deliberation.negotiation_round, "model_calls": len(calls),
            "tokens": sum(item["tokens"] or 0 for item in calls),
            "token_usage_known": all(item["tokens"] is not None for item in calls),
            "billed_cost": None,
            "score": score, "hard_defect_released": case == "hard" and recommended,
            "signoff_retries": sum(max(0, sum(item["role"] == role for item in signoffs) - 1)
                                   for role in {item["role"] for item in signoffs}),
        })
    (args.output / "metrics.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

"""真实模型贯通全链路：跑通人工漏斗三轮 + 设计规格 + 需求规格 + 任务编排。

在 homework1 基线上编织一个"演示决策者"，对 full 流程里的所有人工请求自动应答，
一路采纳推荐到需求规格与任务计划，验证分支自述的最大遗留（真实模型未贯通第三轮与设计交付）。

运行（在 homework1-dev 目录）：
    DEEPSEEK_API_KEY=<key> DEEPSEEK_MODEL=deepseek-flash \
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
from integration.secret_guard import redact_secrets  # noqa: E402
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


def _approval_answer(kind: str, payload: dict) -> dict:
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


def auto_answer(request: dict) -> dict:
    kind = request["kind"]
    payload = request["payload"]

    if kind in {"proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"}:
        return _approval_answer(kind, payload)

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


def _drive_run(service: Service, run_id: str, started: float, label: str = "贯通") -> tuple[dict, dict[str, int]]:
    steps = 0
    seen_kinds: dict[str, int] = {}
    while steps < 400:
        steps += 1
        request = service.request(run_id)
        row = service.store.run(run_id)
        elapsed = int(time.time() - started)
        print(
            f"[{label} {steps:03d}] t+{elapsed}s status={row['status']} stage={row['stage']} "
            + (f"request={request['kind']}" if request else "(无待答请求)"),
            flush=True,
        )
        if request is None:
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
            service.execute(run_id, answer=answer)
        except Exception as exc:  # noqa: BLE001
            print(f"     !! 提交失败 {kind}: {type(exc).__name__}: {str(exc)[:300]}", flush=True)
            break
    return service.store.run(run_id), seen_kinds


def _print_summary(service: Service, run_id: str, seen_kinds: dict[str, int], started: float, title: str) -> None:
    row = service.store.run(run_id)
    board = service.store.board(run_id)
    calls = service.store.call_log(run_id)
    print(f"\n===== {title} =====", flush=True)
    print(f"run_id      = {run_id}", flush=True)
    print(f"status      = {row['status']}", flush=True)
    print(f"stage       = {row['stage']}", flush=True)
    print(f"outcome     = {board.outcome}", flush=True)
    print(f"stop_reason = {board.stop_reason}", flush=True)
    if board.project_result:
        acc = board.project_result.acceptance
        print(f"交付文件    = {len(board.project_result.files)} 个", flush=True)
        print(f"审查提示    = {len(board.project_result.review_notes)} 条", flush=True)
        print(f"本机验收    = {acc.status if acc else 'not_run'} | {acc.summary if acc else ''}", flush=True)
    else:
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


def _export_trace(service: Service, run_id: str, export_dir: Path) -> None:
    from assignment3.observability.collector import collect_trace
    from assignment3.observability.postmortem import render_postmortem_markdown

    export_dir.mkdir(parents=True, exist_ok=True)
    trace = collect_trace(service.store, run_id)
    json_path = export_dir / f"workflow-trace-{run_id}.json"
    md_path = export_dir / f"postmortem-{run_id}.md"
    json_path.write_text(redact_secrets(trace.model_dump_json(indent=2)), encoding="utf-8")
    md_path.write_text(render_postmortem_markdown(trace), encoding="utf-8")
    print(f"[复盘] 已导出 {json_path} 与 {md_path}", flush=True)


def _run_build_phase(service: Service, source_id: str, args, started: float) -> str | None:
    source_row = service.store.run(source_id)
    source_board = service.store.board(source_id)
    if not service.can_build(source_row, source_board):
        print(f"[构建] 跳过：当前状态 status={source_row['status']} 尚不可构建。", flush=True)
        return None
    target_dir = Path(args.build_dir).resolve() if args.build_dir else (
        Path(args.data_dir).resolve() / f"built_project_{source_id}"
    )
    build_id = service.create_build(
        source_id, source_row["revision"], str(target_dir), verify_locally=args.verify_locally,
    )
    print(f"[构建] 新建 build_id={build_id} -> {target_dir} (verify_locally={args.verify_locally})", flush=True)
    service.execute(build_id)
    _, build_seen = _drive_run(service, build_id, started, label="构建")
    _print_summary(service, build_id, build_seen, started, "真实构建结果")
    return build_id


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", help="续跑已有 run_id")
    parser.add_argument("--idea", default=IDEA, help="软件想法文本")
    parser.add_argument("--data-dir", default=str(DATA_DIR), help="工作区数据目录")
    parser.add_argument("--with-build", action="store_true", help="完成后继续执行整包项目构建")
    parser.add_argument("--verify-locally", action="store_true", help="构建时启用本机冷启动验收")
    parser.add_argument("--build-dir", help="构建项目输出目录")
    parser.add_argument("--export-dir", help="导出 A3 Trace JSON 与复盘 Markdown 的目录")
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
        "max_output_tokens": 8192,
        "auto_expand_budget": False,
    })

    service = Service(Path(args.data_dir))
    if args.resume:
        run_id = args.resume
        config = service.config(run_id)
        _VISITS["proposal_confirm"] = 2
        print(f"[贯通] 续跑 run_id={run_id} mode={config.mode}", flush=True)
    else:
        run_id = service.create(args.idea, config)
        print(f"[贯通] 新建 run_id={run_id} mode={config.mode} model={config.model}", flush=True)

    started = time.time()
    if not args.resume:
        service.execute(run_id)
    _, seen_kinds = _drive_run(service, run_id, started)
    _print_summary(service, run_id, seen_kinds, started, "真实贯通结果")

    final_trace_id = run_id
    if args.with_build:
        build_id = _run_build_phase(service, run_id, args, started)
        if build_id:
            final_trace_id = build_id
    if args.export_dir:
        _export_trace(service, final_trace_id, Path(args.export_dir))


if __name__ == "__main__":
    main()

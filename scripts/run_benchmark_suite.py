"""Compare forced deliberation and automatic routing on isolated full workflows."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in (".", "assignment-1", "assignment-2/src", "assignment-3")]

from assignment1.traceability import verify_delivery  # noqa: E402

from integration.benchmark_fixtures import spec_reply  # noqa: E402
from integration.models import configured_model  # noqa: E402
from integration.planning import fingerprint, validate_spec  # noqa: E402
from integration.schemas import RunConfig  # noqa: E402
from integration.secret_guard import redact_secrets  # noqa: E402
from integration.service import Service  # noqa: E402

LIMITS = {"max_calls": 64, "max_tokens": 400_000, "max_seconds": 900}
STRATEGIES = ("deliberate", "auto")
CASES = {
    "01-calculator-or-todo": ("direct", ("四则", "除零")),
    "02-campus-study-space": ("modular", ("筛选", "来源", "更新时间")),
    "03-meeting-room-booking": ("deliberate", ("并发", "冲突", "取消", "记录")),
}


def ideas():
    arithmetic = json.loads((ROOT / "assignment-2/specs/arithmetic-design.json").read_text("utf8"))
    study = spec_reply("requirements_spec", {"idea": "校园自习空间查询"})
    rooms = spec_reply("requirements_spec", {"idea": "会议室预约"})
    search, freshness = study["requirements"][:2]
    return {
        "01-calculator-or-todo": arithmetic["title"] + "计算器。" + arithmetic["overview"] + "提示除零错误。",
        "02-campus-study-space": study["title"] + "，使用公开数据，分为多模块。"
        + search["description"] + "。" + freshness["description"] + "。",
        "03-meeting-room-booking": rooms["title"] + "。"
        + "".join(r["description"] + "。" + r["acceptance"] for r in rooms["requirements"]),
    }


def configuration(strategy, real):
    provider = configured_model() if real else RunConfig()
    return RunConfig.model_validate({
        **provider.model_dump(), **LIMITS, "workflow_mode": "full", "technical_mode": False,
        "deliberation_tier": strategy, "human_funnel": True, "decision_policy": True,
        "autonomous_intake": True, "concurrency": 1, "auto_expand_budget": False,
    })


def answer(request, real):
    kind, payload = request["kind"], request["payload"]
    if real:
        print(redact_secrets(json.dumps(request, ensure_ascii=False)), flush=True)
        value = json.loads(input("请核对当前请求并输入 value 的 JSON 对象（空行中止）\n"))
        if value == {"stop": True}:
            raise ValueError("已停止真实评测")
        reason = input("请填写决定理由\n")
    elif kind == "funnel_directions":
        value = {"option_ids": payload["recommended_ids"][:3], "keep_recommended": True}
    elif kind == "select":
        value = {"option_id": payload["recommended_id"]}
    elif kind == "funnel_tradeoff":
        value = {"choice": "accept"}
    elif kind in {"proposal_confirm", "requirements_confirm", "design_confirm", "plan_confirm"}:
        value = {"snapshot": payload["snapshot"], "approve": True}
        if payload.get("needs_risk_ack"):
            value["risk_ack"] = True
    else:
        raise ValueError(f"未预期的模拟门禁 {kind}")
    return {"request_id": request["id"], "value": value,
            "reason": reason if real else "离线评测模拟决定"}


def validity(board):
    eng = board.engineering
    if not eng or not eng.design:
        return False, False
    try:
        validate_spec(eng.design)
        verify_delivery(board)
    except ValueError:
        return False, False
    if not eng.plan or eng.plan_approval != fingerprint(eng.plan):
        return True, False
    try:
        verify_delivery(board, with_plan=True)
    except ValueError:
        return True, False
    return True, True


def measure(idea, strategy, real=False):
    config = configuration(strategy, real)
    with tempfile.TemporaryDirectory(prefix="se-benchmark-") as directory:
        service = Service(Path(directory))
        key = service.create(idea, config)
        row = service.execute(key)
        gates = []
        for _ in range(20):
            request = service.request(key)
            if not request:
                break
            gates.append(request["kind"])
            row = service.execute(key, answer(request, real), demo=not real)
        board = service.store.board(key)
        spec_valid, plan_valid = validity(board)
        design = board.engineering.design
        return {
            "strategy": strategy, "selected_tier": board.deliberation.selected_tier,
            "status": row["status"], "stage": row["stage"], "gates": gates,
            "requirements": [r.description for r in design.requirements] if design else [],
            "spec_valid": spec_valid, "plan_valid": plan_valid,
            **service.run_metrics(key)["totals"],
        }


def problems(rows, real=False):
    errors = []
    expected = [(case, strategy) for case in CASES for strategy in STRATEGIES]
    if [(r["case"], r["strategy"]) for r in rows] != expected:
        return ["案例或对照组不完整"]
    for row in rows:
        tier, terms = CASES[row["case"]]
        label = row["case"] + "/" + row["strategy"]
        if row["selected_tier"] != (tier if row["strategy"] == "auto" else "deliberate"):
            errors.append(label + " 路由与预期不符")
        if row["status"] != "completed" or not row["spec_valid"] or not row["plan_valid"]:
            errors.append(label + " 未完成有效交付，停在 " + row["stage"])
        if not real and not all(term in "".join(row["requirements"]) for term in terms):
            errors.append(label + " 模拟需求偏离案例")
        if row["unmetered"] or min(row[k] for k in ("calls", "input_tokens", "output_tokens")) <= 0:
            errors.append(label + " 调用计量不完整")
        if row["calls"] > LIMITS["max_calls"] or row["tokens"] > LIMITS["max_tokens"]:
            errors.append(label + " 超出预算")
    base, auto = rows[:2]
    for metric, threshold in (("calls", 50), ("input_tokens", 30), ("tokens", 30)):
        if 100 * auto[metric] > (100 - threshold) * base[metric]:
            errors.append(f"轻量案例 {metric} 降幅未达到 {threshold}%")
    return errors


def report(rows, real):
    errors = problems(rows, real)
    title = "真实模型 · 人工决定" if real else "离线模拟 · Token 为估算值，门禁决定为模拟"
    lines = [
        "# SE-Agents 三档评测", "", title, "",
        "| 案例 | 策略 | 档位 | 状态 | 调用 | 输入 | 输出 | 缓存输入 | 总 Token | 规格有效 | 计划有效 |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---|---|",
    ]
    for row in rows:
        lines.append("| {case} | {strategy} | {selected_tier} | {status} | {calls} | {input_tokens} "
                     "| {output_tokens} | {cached_tokens} | {tokens} | {spec_valid} | {plan_valid} |".format(**row))
    lines.extend(["", "## auto 相对 deliberate 的降幅", ""])
    savings = {}
    for base, auto in zip(rows[::2], rows[1::2], strict=True):
        changes = {k: round(100 * (1 - auto[k] / base[k]), 2) if base[k] else None
                   for k in ("calls", "input_tokens", "tokens")}
        savings[base["case"]] = changes
        values = [f"{k} {v}%" if v is not None else f"{k} 无数据" for k, v in changes.items()]
        lines.append("- " + base["case"] + " · " + "，".join(values))
    lines.extend(["", "## 检查结果", "", *["- " + e for e in errors or ["通过"]]])
    data = {"mode": "real" if real else "mock", "estimated": not real, "limits_per_run": LIMITS,
            "rows": rows, "savings_percent": savings, "errors": errors}
    return data, "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="离线模拟（默认）")
    mode.add_argument("--real", action="store_true", help="使用真实模型并逐项人工确认，可能产生费用")
    parser.add_argument("--check", action="store_true", help="校验失败时返回非零退出码")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args(argv)
    if args.real and not sys.stdin.isatty():
        parser.error("真实模式需要交互式终端逐项核对决定")
    if args.real:
        load_dotenv(ROOT / ".env", encoding="utf-8-sig")
        print("真实模型共 6 轮，每轮预算上限 64 次请求、400000 Token、900 秒，可能产生费用。")
    rows = []
    for case, idea in ideas().items():
        for strategy in STRATEGIES:
            print(case, strategy, idea, flush=True)
            rows.append({"case": case, "idea": idea, **measure(idea, strategy, args.real)})
    data, markdown = report(rows, args.real)
    output = args.output_dir or ROOT / "data/benchmarks" / data["mode"]
    output.mkdir(parents=True, exist_ok=True)
    for name, body in [("benchmark.json", json.dumps(data, ensure_ascii=False, indent=2)),
                       ("benchmark.md", markdown)]:
        (output / name).write_text(redact_secrets(body), encoding="utf8")
    print(redact_secrets(markdown))
    return int(args.check and bool(data["errors"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, ValueError) as exc:
        sys.exit(redact_secrets(f"评测中止，未完成全部对照。{exc}"))

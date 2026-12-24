"""Isolated full workflow. Real decisions are entered interactively."""
import argparse
import io
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in (".", "assignment-1", "assignment-2/src", "assignment-3")]

from assignment3.project import recover_project  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from orchestrator.contracts import validate_design_spec, validate_handoff_manifest  # noqa: E402

from integration.acceptance import trace_matrix  # noqa: E402
from integration.delivery import delivery_evidence  # noqa: E402
from integration.model_routes import resolve_model  # noqa: E402
from integration.models import configured_model  # noqa: E402
from integration.schemas import RunConfig  # noqa: E402
from integration.secret_guard import redact_secrets  # noqa: E402
from integration.service import Service  # noqa: E402
from integration.spec_adapter import handoff_zip, standalone_plan  # noqa: E402
from scripts.run_benchmark_suite import answer  # noqa: E402

IDEAS = {
    "A": "静态网页四则运算练习系统。依次生成加减乘除，检查答案并计分，答错显示正确答案。"
         "使用 index.html、Node.js 自动化测试。题目、数字输入、反馈、下一题和计分元素的 id "
         "依次为 question、answer、result、next、score。题目格式为整数 运算符 整数，使用 +-*/，除法整除。"
         "表单提交，答对显示正确，计分显示答对数 / 总题数。",
    "B": "校园自习空间查询系统，使用公开或授权数据，按楼栋和开放状态筛选，展示来源和更新时间。"
         "支持提交纠错并在重启后查询，使用 Python、SQLite 和浏览器页面。",
}


def save(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(redact_secrets(text), encoding="utf8")
    tmp.replace(path)


def drive(service, key, real, state, resume=False):
    for _ in range(64):
        row = service.store.run(key)
        state["stage"] = row["stage"]
        request = service.request(key)
        if resume and row["status"] == "partial" and not request:
            board = service.store.board(key)
            if any(check(row, board) for check in (
                service.can_recover_report, service.can_recover_plan, service.can_recover_requirements
            )):
                resume = False
                service.execute(key)
                continue
        if request:
            state["stage"] = request["kind"]
            print(key, state["stage"], flush=True)
            service.execute(key, answer(request, real), demo=not real)
        elif row["status"] in {"queued", "failed", "interrupted"}:
            service.execute(key)
        else:
            return row
        row = service.store.run(key)
        if row["status"] in {"failed", "interrupted"}:
            return row
    raise ValueError("超过人工节点上限")


def configuration(args, real):
    if real:
        load_dotenv(ROOT / ".env", encoding="utf-8-sig")
        cfg = configured_model()
        routes = [(g, resolve_model(cfg, g)) for g in ("DRAFT", "CODE", "REVIEW")]
        if not args.max_calls or args.max_calls < 2 or not sys.stdin.isatty():
            raise ValueError("真实运行需交互终端及 --max-calls 总请求上限")
        for group, route in routes:
            print(group, route.name, route.endpoint)
        print("总请求上限", args.max_calls, "将本机执行生成代码，请使用隔离环境。")
        if input("确认配置、预算及执行风险后输入 RUN：") != "RUN":
            raise ValueError("未授权")
    else:
        cfg = RunConfig(model="mock-arithmetic" if args.case == "A" else "mock-campus")
    cfg = RunConfig.model_validate({**cfg.model_dump(), "workflow_mode": "full",
        "explicit_spec_approval": True, "autonomous_intake": True, "human_funnel": True, "condition_attestation": True,
        "max_calls": args.max_calls if real else 100, "auto_expand_budget": False,
        "max_output_tokens": 8192})
    return cfg


def check_practice(out, result, state):
    from orchestrator.verification import check

    from integration.practice_check import exercise

    root = out / "project"
    if "index.html" not in (root / "README.md").read_text(encoding="utf8"):
        raise ValueError("README 未说明 index.html 入口")
    modules = ROOT / "data/browser/node_modules"
    if modules.is_dir():
        os.environ.setdefault("NODE_PATH", str(modules))
    files = {name: (root / name).read_text(encoding="utf8") for name in result.files}
    state["standalone_browser"] = check(files, None)
    if state["standalone_browser"]["errors"]:
        raise ValueError(str(state["standalone_browser"]["errors"]))
    state["interaction"] = exercise(root)


def execute(args, state):
    out = args.output_dir.resolve()
    real = args.real
    cfg = configuration(args, real)
    service = Service(out / "session")
    if args.resume:
        key = state["source"]
        saved = service.config(key)
        if (saved.mode, saved.model, saved.max_calls, saved.base_url) != (
                cfg.mode, cfg.model, cfg.max_calls, cfg.base_url):
            raise ValueError("续跑模式、模型、地址或预算与原会话不一致")
    else:
        key = state["source"] = service.create(IDEAS[args.case], cfg)
        save(out / "report.json", state)
    save(out / "report.json", state)
    try:
        row = drive(service, key, real, state, args.resume)
        board = service.store.board(key)
        state["stage"] = row["stage"]
        if not service.can_build(row, board):
            raise ValueError(str(board.stop_reason or row.get("error") or row["status"]))
        state["stage"] = "handoff"
        eng = board.engineering
        package = handoff_zip(eng, key)
        with zipfile.ZipFile(io.BytesIO(package)) as z:
            validate_handoff_manifest(json.loads(z.read("manifest.json")))
            spec = validate_design_spec(json.loads(z.read("spec.json")))
            plan = standalone_plan(spec, json.loads(z.read("plan.json")))
        (out / "handoff.zip").write_bytes(package)
        save(out / "standalone.json", plan)
        save(out / "matrix.json", trace_matrix(board))
        state["orchestration"] = "completed"
        state["task_outputs"] = {k: bool(t.output) for k, t in eng.tasks.items()}
        state["stage"] = "create_build"
        if not state.get("build"):
            remaining = cfg.max_calls - len(service.store.call_log(key))
            if remaining <= 0:
                raise ValueError("构建请求预算耗尽")
            state["build"] = service.create_build(key, row["revision"], str(out / "project"),
                verify_locally=True, use_source_config=True, build_max_calls=remaining)
            save(out / "report.json", state)
        build = state["build"]
        row = drive(service, build, real, state)
        state["stage"] = row["stage"]
        delivery = service.store.board(build)
        state["origin"] = delivery.project_build.model_dump()
        result = delivery.project_result
        if not result:
            raise ValueError(str(delivery.stop_reason or row.get("error") or row["status"]))
        if recover_project(delivery.project_build, build) != result:
            raise ValueError("交付文件哈希或构建标记不匹配")
        evidence = delivery_evidence(delivery)
        save(out / "delivery.json", evidence)
        state["files"] = result.files
        state["build_written"] = True
        state["review"] = result.review_notes
        state["stage"] = "manifest"
        if evidence["deviations"]:
            raise ValueError(str(evidence["deviations"]))
        state["stage"] = "runtime"
        acceptance = result.acceptance
        state["runtime"] = acceptance.model_dump() if acceptance else None
        if row["status"] != "completed" or not acceptance or acceptance.status != "passed":
            raise ValueError(str(delivery.stop_reason))
        if acceptance.browser_smoke["status"] != "passed" or not acceptance.test_metrics.get("passed"):
            raise ValueError("未验证浏览器或自动化测试")
        if args.case == "B" and acceptance.persistence_check["status"] != "passed":
            raise ValueError("未验证重启持久化")
        if args.case == "A":
            state["stage"] = "browser_interaction"
            check_practice(out, result, state)
        state["stage"] = "complete"
        state["status"] = "passed"
    finally:
        for name in ("source", "build"):
            if state.get(name):
                save(out / f"{name}-trace.json", service.store.trace_bundle(state[name]))
                calls = service.store.call_log(state[name])
                state.setdefault("usage", {})[name] = dict(
                    calls=len(calls), tokens=sum(c["tokens"] or 0 for c in calls),
                    elapsed=sum(c["elapsed"] or 0 for c in calls), estimated=not real,
                )


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mock", action="store_true")
    modes.add_argument("--real", action="store_true")
    parser.add_argument("--case", choices=IDEAS, default="A")
    parser.add_argument("--max-calls", type=int)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/full_e2e")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    path = out / "report.json"
    state = {"mode": "real" if args.real else "mock", "case": args.case, "simulated_decisions": not args.real}
    if args.resume:
        old = json.loads(path.read_text(encoding="utf8"))
        if any(old[k] != v for k, v in state.items()) or not old.get("source"):
            parser.error("续跑须匹配已有案例和模式")
        state.update({k: old[k] for k in ("source", "build") if k in old})
    elif any(out.iterdir()):
        parser.error("请使用空目录或 --resume")
    state.update(status="incomplete", stage="preflight")
    try:
        execute(args, state)
    except Exception as exc:
        state.update(status="blocked", error=redact_secrets(f"{type(exc).__name__}: {exc}"))
        print(state["stage"], state["error"], file=sys.stderr)
    save(path, state)
    print(path, state["status"])
    return int(state["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())

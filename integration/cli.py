from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

from integration.models import configured_model
from integration.reporting import export_json, export_markdown
from integration.schemas import Frame, RunConfig
from integration.secret_guard import redact_secrets
from integration.service import Busy, Service
from integration.storage import Store


def read_idea(path: Path) -> str:
    if path.suffix.lower() not in {".txt", ".md"}:
        raise ValueError("请选择 UTF-8 .txt 或 .md 文件。")
    with path.open("rb") as stream:
        data = stream.read(1_048_577)
    if len(data) > 1_048_576:
        raise ValueError("文件超过 1 MiB。")
    return data.decode("utf-8-sig")


def describe(service: Service, run_id: str) -> dict:
    row = service.store.run(run_id)
    board = service.store.board(run_id, row["revision"])
    description = {
        "id": run_id,
        "status": row["status"],
        "stage": row["stage"],
        "revision": row["revision"],
        "reason": board.stop_reason or row["error"],
        "request": service.request(run_id),
    }
    config = service.config(run_id)
    if config.workflow_mode == "full":
        description["run_metrics"] = service.run_metrics(run_id)
    if config.uses_funnel:
        description["metrics"] = service.store.stage_metrics(run_id)
        if f := board.deliberation.funnel_state:
            description["snapshots"] = [x.model_dump() for x in f.stage_snapshots]
    if pause := service.resumable_pause(row, board, config):
        verdict = board.deliberation.convergence if board.deliberation else None
        description["pause"] = {**pause.model_dump(), "pending_ids": verdict.pending_ids if verdict else []}
        if pause.kind != "graph_steps":
            current, maximum = service.resume_bounds(pause, config)
            description["pause"].update(current_limit=current, maximum_limit=maximum)
    return description


def demo(service: Service, blocked: bool) -> str:
    run_id = service.create(
        "开发一个帮助大学生查找和预约校园自习空间的软件。",
        RunConfig(),
        Frame(
            audience="在校大学生",
            goal="减少查找开放自习空间的时间",
            constraints="六周课程项目，先用公开或授权数据验证原型。",
        ),
    )
    service.execute(run_id)
    while request := service.request(run_id):
        if request["kind"] == "resolve" and request["payload"]["issue"]["kind"] == "value":
            value = {"choice": "优先快速验证查询价值，接受人工更新的维护成本。"}
        elif request["kind"] == "resolve":
            value = {"verdict": "defer"}
        elif request["kind"] == "select":
            value = {"option_id": "OPT-002" if blocked else "OPT-001"}
        elif request["kind"] == "funnel_directions":
            value = {"option_ids": request["payload"]["recommended_ids"], "keep_recommended": True}
        elif request["kind"] == "funnel_tradeoff":
            value = {"choice": "accept"}
        elif request["kind"] == "condition_attest":
            value = {
                "snapshot": request["payload"]["snapshot"],
                "confirmor": "模拟演示确认人",
                "conditions": [
                    {
                        "ref": ref, "verdict": "supported", "source": "模拟演示用书面依据",
                        "excerpt": "模拟场景中由确认人签署的授权说明。",
                    }
                    for ref in request["payload"]["conditions"]
                ],
            }
        else:
            raise RuntimeError("模拟样例遇到未知人工步骤。")
        service.execute(
            run_id,
            {
                "request_id": request["id"],
                "value": value,
                "reason": "内置模拟场景的演示决策。",
            },
            demo=True,
        )
    return run_id


def trace_output(data_dir: Path, run_id: str, fmt: str) -> str:
    from assignment3.observability import collect_trace, render_postmortem_markdown

    # Service startup recovers workers. Isolate Store bootstrap and legacy migrations
    # in a consistent SQLite snapshot, including any committed WAL records.
    path = (data_dir / "workshop.sqlite").resolve()
    if not path.is_file():
        raise ValueError("找不到工作台数据库。")
    with TemporaryDirectory(prefix="se-trace-") as folder:
        snapshot = Path(folder) / "trace.sqlite"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
        bundle = collect_trace(Store(snapshot), run_id)
        text = bundle.model_dump_json(indent=2) if fmt == "json" else render_postmortem_markdown(bundle)
        return redact_secrets(text)


def main() -> None:
    load_dotenv(Path.cwd() / ".env", encoding="utf-8-sig")
    parser = argparse.ArgumentParser(prog="se-agents", description="黑板驱动的多专家软件创意论证")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="读取软件想法并使用真实模型生成技术报告")
    start.add_argument("file", type=Path)
    start.add_argument("--max-tokens", type=int, help="可选累计 Token 上限，默认不限")
    start.add_argument("--tier", choices=["auto", "direct", "modular", "deliberate"], default="auto")
    start.add_argument("--workflow", choices=["full", "planning", "legacy"], default="full")
    start.add_argument("--max-parallel", type=int, choices=range(1, 5), default=2)
    start.add_argument(
        "--no-escalate-on-stall", action="store_true", help=argparse.SUPPRESS,
    )
    start.add_argument(
        "--no-autonomous-intake", action="store_true",
        help="保留前置人工澄清：范围歧义会先打断用户，而不是采用默认假设留待末端确认。",
    )
    start.add_argument(
        "--no-human-funnel", action="store_true",
        help="关闭人工引导漏斗：不在方向筛选/方案选择/取舍确认三处引入人工决策。",
    )
    start.add_argument(
        "--no-condition-attestation", action="store_true",
        help="关闭人工书面确认：条件性规格批准后直接停在待验证条件，不请人逐条书面确认依据。",
    )
    for name in ("show", "cancel"):
        commands.add_parser(name).add_argument("run_id")
    resume = commands.add_parser("resume", help="继续已中断的任务或从限额停机恢复")
    resume.add_argument("run_id")
    resume.add_argument("--revision", type=int, help="show 显示的停机版本")
    resume.add_argument("--limit", type=int, help="触发停机的阶段或任务的新累计上限")
    change = commands.add_parser("reopen", help="申请单项范围变更，另行回复批准或拒绝")
    change.add_argument("run_id")
    change.add_argument("file", type=Path)
    answer = commands.add_parser("answer")
    answer.add_argument("run_id")
    answer.add_argument("file", type=Path, help="包含 request_id、value、reason 的 JSON")
    reply = commands.add_parser("reply", help="用自然语言回答当前问题")
    reply.add_argument("run_id")
    reply.add_argument("text")
    trace = commands.add_parser("trace", help="只读导出全流程 Trace 或 Markdown 复盘")
    trace.add_argument("run_id")
    trace.add_argument("--format", choices=["json", "markdown"], default="json")
    export = commands.add_parser("export")
    export.add_argument("run_id")
    export.add_argument("--format", choices=["markdown", "json"], default="markdown")
    handoff = commands.add_parser("inspect-handoff", help="检查Part-2交接目录是否可进入Part-3验收")
    handoff.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "inspect-handoff":
            from assignment3.handoff import inspect_handoff

            print(json.dumps(inspect_handoff(args.directory), ensure_ascii=False, indent=2))
            return
        if args.command == "trace":
            print(trace_output(args.data_dir, args.run_id, args.format))
            return
        service = Service(args.data_dir)
        if args.command == "start":
            if args.max_tokens is not None and args.max_tokens < 1:
                raise ValueError("Token 上限须为正整数")
            config = configured_model().model_copy(update={
                "workflow_mode": args.workflow, "deliberation_tier": args.tier, "max_parallel_tasks": args.max_parallel,
                "chat_mode": args.workflow == "full", "max_tokens": args.max_tokens, "max_output_tokens": 8192,
                "autonomous_intake": args.workflow == "full" and not args.no_autonomous_intake,
                "human_funnel": args.workflow == "full" and not args.no_human_funnel,
                "condition_attestation": (
                    args.workflow == "full" and not args.no_condition_attestation
                ),
            })
            run_id = service.create(read_idea(args.file), config)
            service.execute(run_id)
        else:
            run_id = args.run_id
            if (
                args.command in {"resume", "answer", "reply"}
                and service.config(run_id).mode == "mock"
            ):
                raise ValueError("历史模拟任务只供查看。请使用真实模型新建技术报告任务。")
            if args.command == "resume":
                service.execute(run_id, budget_revision=args.revision, resume_limit=args.limit)
            elif args.command == "reopen":
                service.execute(run_id, reopen=json.loads(args.file.read_text(encoding="utf-8")))
            elif args.command == "answer":
                service.execute(run_id, json.loads(args.file.read_text(encoding="utf-8")))
            elif args.command == "reply":
                pending = service.request(run_id)
                if pending is None:
                    raise ValueError("当前任务没有等待回答的问题。")
                service.execute(run_id, chat=(pending["id"], args.text))
            elif args.command == "cancel":
                service.store.request_cancel(run_id)
            elif args.command == "export":
                run = service.store.run(run_id)
                board = service.store.board(run_id, run["revision"])
                render = export_json if args.format == "json" else export_markdown
                print(render(board, service.config(run_id), run, service.store.call_log(run_id)))
                return
        print(redact_secrets(json.dumps(describe(service, run_id), ensure_ascii=False, indent=2)))
    except (ValueError, OSError, Busy, sqlite3.Error) as exc:
        parser.exit(2, redact_secrets(f"{exc}\n"))


if __name__ == "__main__":
    main()

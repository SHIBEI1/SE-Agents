"""Command-line controls for the homework 2 orchestration prototype."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import Orchestrator, PlanError, TaskStatus, load_plan


from .agent import decompose
from .agent_executor import execute_agent
from .assembly import assemble
from .executor import execute


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="homework2", description="作业二任务编排原型")
    parser.add_argument("--plan", default="task-plan-v0.1.yaml", help="YAML 任务计划路径")
    parser.add_argument("--db", default="data/orchestration.sqlite3", help="SQLite 状态库路径")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="检查任务计划")
    sub.add_parser("assemble", help="组装已验收的书店源文件")
    sub.add_parser("status", help="显示任务状态")
    for name, help_text in (("start", "启动一个就绪任务"), ("retry", "重试失败任务")):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("task_id")
    run = sub.add_parser('run', help='执行已注册的本地任务')
    run.add_argument('task_id')
    agent = sub.add_parser("agent-run", help="调用模型执行任务")
    agent.add_argument("task_id")
    planner = sub.add_parser("decompose", help="从规格生成任务计划")
    planner.add_argument("specification")
    planner.add_argument("--output", required=True)
    submit = sub.add_parser("submit", help="提交运行结果，进入待验收")
    submit.add_argument("task_id")
    submit.add_argument("result", help="结果摘要或证据位置")
    accept = sub.add_parser("accept", help="记录人工验收通过")
    accept.add_argument("task_id")
    accept.add_argument("--reviewer", required=True)
    accept.add_argument("--evidence", help="人工任务必填：完成证据")
    reject = sub.add_parser("reject", help="验收退回")
    reject.add_argument("task_id")
    reject.add_argument("--reviewer", required=True)
    reject.add_argument("--reason", required=True)
    pause = sub.add_parser("pause", help="暂停任务")
    pause.add_argument("task_id")
    pause.add_argument("--reason", required=True)
    resume = sub.add_parser("resume", help="经人工批准恢复任务")
    resume.add_argument("task_id")
    resume.add_argument("--approver", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "decompose":
            plan = decompose(Path(args.specification).read_text(encoding="utf-8-sig"))
            with Path(args.output).open("x", encoding="utf-8") as output:
                json.dump(plan, output, ensure_ascii=False, indent=2)
            print(args.output)
            return 0
        plan = load_plan(args.plan)
        if args.command == "validate":
            print(f"计划通过结构校验：{plan['plan_id']}，{len(plan['tasks'])} 个任务")
            return 0
        orchestrator = Orchestrator(plan, args.db)
        run_db = Path(args.db).resolve()
        artifact_root = run_db.parent / (run_db.name + ".artifacts")
        if args.command == "assemble":
            print(assemble(orchestrator, artifact_root))
        elif args.command == "status":
            print(json.dumps({key: {"status": rec.status.value, "attempts": rec.attempts,
                                   "result": rec.result, "history": rec.history}
                              for key, rec in orchestrator.records.items()}, ensure_ascii=False, indent=2))
        elif args.command == "start":
            orchestrator.start(args.task_id)
            print(f"已启动 {args.task_id}")
        elif args.command in {"run", "agent-run"}:
            task = next((item for item in plan["tasks"] if item["id"] == args.task_id), None)
            if task is None:
                raise PlanError(f"未知任务：{args.task_id}")

            runner = execute_agent if args.command == "agent-run" else execute
            evidence = runner(orchestrator, task, artifact_root)
            print(f"等待验收，证据：{evidence}")
        elif args.command == "submit":
            orchestrator.submit_result(args.task_id, args.result)
            print(f"{args.task_id} 已提交，等待验收")
        elif args.command == "accept":
            orchestrator.accept(args.task_id, args.reviewer, args.evidence)
            print(f"已记录 {args.task_id} 验收通过")
        elif args.command == "reject":
            orchestrator.reject(args.task_id, args.reviewer, args.reason)
            print(f"已退回 {args.task_id}")
        elif args.command == "retry":
            orchestrator.retry(args.task_id)
            print(f"已登记 {args.task_id} 重试")
        elif args.command == "pause":
            orchestrator.pause(args.task_id, args.reason)
            print(f"已暂停 {args.task_id}")
        elif args.command == "resume":
            orchestrator.resume(args.task_id, args.approver)
            print(f"已恢复 {args.task_id}")
        return 0
    except (PlanError, OSError) as exc:
        print(f"计划/状态错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())




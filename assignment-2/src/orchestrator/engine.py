"""Persistent task lifecycle for the homework 2 orchestrator prototype."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from .plan import PlanError, validate_plan


class TaskStatus(StrEnum):
    BLOCKED = "blocked"
    READY = "ready"
    RUNNING = "running"
    AWAITING_ACCEPTANCE = "awaiting_acceptance"
    DONE = "done"
    FAILED = "failed"
    PAUSED = "paused"


@dataclass
class TaskRecord:
    task_id: str
    status: TaskStatus
    attempts: int = 0
    result: str | None = None
    history: list[str] = field(default_factory=list)


class Orchestrator:
    """Schedule a validated DAG and persist task states and event history."""

    def __init__(self, plan: dict[str, Any], db_path: str | Path = "homework2.sqlite3") -> None:
        validate_plan(plan)
        self.specification = plan.get("specification", "")
        self._tasks = {task["id"]: task for task in plan["tasks"]}
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_store()
        signature = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS plan_identity (signature TEXT NOT NULL)")
            row = db.execute("SELECT signature FROM plan_identity").fetchone()
            if row and row["signature"] != signature:
                raise PlanError("计划内容已改变，请为新计划使用新的状态库")
            if row is None:
                if db.execute("SELECT COUNT(*) FROM task_state").fetchone()[0]:
                    raise PlanError("旧状态库缺少计划版本信息，请指定新状态库")
                db.execute("INSERT INTO plan_identity VALUES (?)", (signature,))
        self._initialize_records()
        self._refresh_ready()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize_store(self) -> None:
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS task_state (
                task_id TEXT PRIMARY KEY, status TEXT NOT NULL, attempts INTEGER NOT NULL,
                result TEXT, history_json TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS task_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
                event TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    def _initialize_records(self) -> None:
        with self._connect() as db:
            rows = db.execute("SELECT task_id FROM task_state").fetchall()
            existing = {row["task_id"] for row in rows}
            planned = set(self._tasks)
            if existing and existing != planned:
                raise PlanError("数据库中的任务集合与当前计划不同；请为新计划指定新的数据库文件")
            for task_id in self._tasks:
                db.execute("""INSERT OR IGNORE INTO task_state
                    (task_id, status, attempts, result, history_json)
                    VALUES (?, ?, 0, NULL, '[]')""", (task_id, TaskStatus.BLOCKED.value))
                if task_id not in existing:
                    self._event(db, task_id, "plan_loaded", None)

    @staticmethod
    def _event(db: sqlite3.Connection, task_id: str, event: str, detail: str | None) -> None:
        db.execute("INSERT INTO task_events(task_id,event,detail) VALUES (?,?,?)", (task_id, event, detail))

    def _record(self, task_id: str) -> TaskRecord:
        with self._connect() as db:
            row = db.execute("SELECT * FROM task_state WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise PlanError(f"未知任务：{task_id}")
        return TaskRecord(task_id, TaskStatus(row["status"]), row["attempts"], row["result"], json.loads(row["history_json"]))

    @property
    def records(self) -> dict[str, TaskRecord]:
        return {task_id: self._record(task_id) for task_id in self._tasks}

    def ready_tasks(self) -> list[str]:
        self._refresh_ready()
        return [task_id for task_id in self._tasks if self._record(task_id).status == TaskStatus.READY]

    def start(self, task_id: str) -> None:
        record = self._record(task_id)
        if record.status != TaskStatus.READY:
            raise PlanError(f"任务 {task_id} 当前不可启动：{record.status}")
        record.status = TaskStatus.RUNNING
        record.attempts += 1
        record.history.append("started")
        self._save(record, "started")

    def fail(self, task_id: str, reason: str) -> None:
        record = self._record(task_id)
        if record.status != TaskStatus.RUNNING:
            raise PlanError(f"任务 {task_id} 不在运行状态")
        record.status = TaskStatus.FAILED
        record.result = reason
        record.history.append("execution_failed")
        self._save(record, "execution_failed", reason)

    def submit_result(self, task_id: str, result: str) -> None:
        record = self._record(task_id)
        if record.status != TaskStatus.RUNNING:
            raise PlanError(f"任务 {task_id} 不在运行状态")
        record.result = result
        record.status = TaskStatus.AWAITING_ACCEPTANCE
        record.history.append("result_submitted")
        self._save(record, "result_submitted", result)

    def accept(self, task_id: str, reviewer: str, human_evidence: str | None = None) -> None:
        record = self._record(task_id)
        if record.status != TaskStatus.AWAITING_ACCEPTANCE:
            raise PlanError(f"任务 {task_id} 当前没有待验收结果")
        if self._tasks[task_id]["type"] == "human" and not (human_evidence and human_evidence.strip()):
            raise PlanError("人工任务必须填写验收证据")
        if not reviewer.strip():
            raise PlanError("验收人不能为空")
        if record.result and Path(record.result).is_file():
            evidence_file = Path(record.result)
            evidence = json.loads(evidence_file.read_text(encoding="utf-8-sig"))
            for relative, expected in evidence.get("sha256", {}).items():
                source = (evidence_file.parent / relative).resolve()
                if not source.is_relative_to(evidence_file.parent.resolve()):
                    raise PlanError("验收产物路径越界")
                if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
                    raise PlanError(f"产物已变更，需重新检查：{relative}")
        record.status = TaskStatus.DONE
        record.history.append(f"accepted_by:{reviewer}")
        self._save(record, "accepted", f"{reviewer}: {human_evidence}" if human_evidence else reviewer)
        self._refresh_ready()

    def reject(self, task_id: str, reviewer: str, reason: str) -> None:
        record = self._record(task_id)
        if record.status != TaskStatus.AWAITING_ACCEPTANCE:
            raise PlanError(f"任务 {task_id} 当前没有待验收结果")
        if not reviewer.strip() or not reason.strip():
            raise PlanError("退回时必须填写验收人和原因")
        record.status = TaskStatus.FAILED
        record.result = reason
        record.history.append(f"rejected_by:{reviewer}:{reason}")
        self._save(record, "rejected", f"{reviewer}: {reason}")

    def retry(self, task_id: str) -> None:
        record = self._record(task_id)
        if record.status != TaskStatus.FAILED:
            raise PlanError(f"任务 {task_id} 不是失败状态，不能重试")
        record.status = TaskStatus.READY if self._dependencies_done(task_id) else TaskStatus.BLOCKED
        record.history.append("retry_requested")
        self._save(record, "retry_requested")

    def pause(self, task_id: str, reason: str) -> None:
        record = self._record(task_id)
        if record.status not in {TaskStatus.READY, TaskStatus.BLOCKED, TaskStatus.FAILED}:
            raise PlanError(f"任务 {task_id} 当前不能暂停：{record.status}")
        if not reason.strip():
            raise PlanError("暂停原因不能为空")
        record.status = TaskStatus.PAUSED
        record.history.append(f"paused:{reason}")
        self._save(record, "paused", reason)

    def resume(self, task_id: str, approver: str) -> None:
        record = self._record(task_id)
        if record.status != TaskStatus.PAUSED:
            raise PlanError(f"任务 {task_id} 当前未暂停")
        if not approver.strip():
            raise PlanError("恢复审批人不能为空")
        record.status = TaskStatus.READY if self._dependencies_done(task_id) else TaskStatus.BLOCKED
        record.history.append(f"resumed_by:{approver}")
        self._save(record, "resumed", approver)

    def _save(self, record: TaskRecord, event: str, detail: str | None = None) -> None:
        with self._connect() as db:
            db.execute("""UPDATE task_state SET status=?, attempts=?, result=?, history_json=?
                WHERE task_id=?""", (record.status.value, record.attempts, record.result,
                json.dumps(record.history, ensure_ascii=False), record.task_id))
            self._event(db, record.task_id, event, detail)

    def _dependencies_done(self, task_id: str) -> bool:
        return all(self._record(dep).status == TaskStatus.DONE for dep in self._tasks[task_id]["depends_on"])

    def _refresh_ready(self) -> None:
        for task_id in self._tasks:
            record = self._record(task_id)
            if record.status == TaskStatus.BLOCKED and self._dependencies_done(task_id):
                record.status = TaskStatus.READY
                record.history.append("dependencies_satisfied")
                self._save(record, "ready")







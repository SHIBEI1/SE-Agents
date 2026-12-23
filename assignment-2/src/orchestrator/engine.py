"""Persistent task lifecycle for the homework 2 orchestrator prototype.

This module is deliberately small, but it makes one guarantee explicit:
state transitions are compare-and-swap updates inside a single SQLite
``BEGIN IMMEDIATE`` transaction.  State and its event are written together,
so two concurrent callers cannot both start the same task or overwrite each
other's state with an old snapshot.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Iterator

from .plan import PlanError, validate_plan


class TaskStatus(StrEnum):
    BLOCKED = "blocked"
    READY = "ready"
    RUNNING = "running"
    AWAITING_ACCEPTANCE = "awaiting_acceptance"
    DONE = "done"
    ARTIFACT_VERIFIED = "artifact_verified"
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
    """Schedule a validated DAG and persist task states and event history.

    ``recover_running=True`` is intended for the dashboard start-up path: a
    task left in ``running`` after a process restart is moved to ``failed``
    with an explicit reason instead of remaining stuck forever.  Callers that
    may coexist with another live process should leave it disabled.
    """

    def __init__(
        self,
        plan: dict[str, Any],
        db_path: str | Path = "homework2.sqlite3",
        *,
        recover_running: bool = False,
        trial: bool = False,
    ) -> None:
        validate_plan(plan)
        self.trial = trial
        self.plan = plan
        self.specification = plan.get("specification", "")
        self._tasks = {task["id"]: task for task in plan["tasks"]}
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_store()
        self._verify_identity(plan)
        self._initialize_records()
        if recover_running:
            self.recover_running()
        self.refresh_ready()

    # ------------------------------------------------------------------
    # Connections and transactions
    # ------------------------------------------------------------------

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._db_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            db.close()

    def _read_records(self) -> dict[str, TaskRecord]:
        db = sqlite3.connect(self._db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            rows = db.execute("SELECT * FROM task_state").fetchall()
        finally:
            db.close()
        return {
            row["task_id"]: TaskRecord(
                task_id=row["task_id"],
                status=TaskStatus(row["status"]),
                attempts=row["attempts"],
                result=row["result"],
                history=json.loads(row["history_json"]),
            )
            for row in rows
        }

    def _read_record(self, db: sqlite3.Connection, task_id: str) -> TaskRecord:
        row = db.execute("SELECT * FROM task_state WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise PlanError(f"未知任务：{task_id}")
        return TaskRecord(
            task_id=row["task_id"],
            status=TaskStatus(row["status"]),
            attempts=row["attempts"],
            result=row["result"],
            history=json.loads(row["history_json"]),
        )

    # ------------------------------------------------------------------
    # Schema, plan identity, initial records
    # ------------------------------------------------------------------

    def _initialize_store(self) -> None:
        with self._transaction() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS task_state (
                task_id TEXT PRIMARY KEY, status TEXT NOT NULL, attempts INTEGER NOT NULL,
                result TEXT, history_json TEXT NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS task_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
                event TEXT NOT NULL, detail TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"""
            )

    @staticmethod
    def _signature(plan: dict[str, Any]) -> str:
        payload = json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()
        return hashlib.sha256(payload).hexdigest()

    def _verify_identity(self, plan: dict[str, Any]) -> None:
        signature = self._signature(plan)
        if self.trial:
            signature = f"trial:{signature}"
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS plan_identity (signature TEXT NOT NULL)")
            row = db.execute("SELECT signature FROM plan_identity").fetchone()
            if row and row["signature"] != signature:
                raise PlanError("计划内容已改变，请为新计划使用新的状态库")
            if row is None:
                if db.execute("SELECT COUNT(*) FROM task_state").fetchone()[0]:
                    raise PlanError("旧状态库缺少计划版本信息，请指定新状态库")
                db.execute("INSERT INTO plan_identity VALUES (?)", (signature,))

    def _initialize_records(self) -> None:
        with self._transaction() as db:
            existing = {row["task_id"] for row in db.execute("SELECT task_id FROM task_state")}
            planned = set(self._tasks)
            if existing and existing != planned:
                raise PlanError("数据库中的任务集合与当前计划不同；请为新计划指定新的数据库文件")
            for task_id in self._tasks:
                db.execute(
                    """INSERT OR IGNORE INTO task_state
                    (task_id, status, attempts, result, history_json)
                    VALUES (?, ?, 0, NULL, '[]')""",
                    (task_id, TaskStatus.BLOCKED.value),
                )
                if task_id not in existing:
                    self._event(db, task_id, "plan_loaded", None)

    def recover_running(self) -> list[str]:
        """Move interrupted running tasks to failed with an explicit reason."""
        recovered: list[str] = []
        with self._transaction() as db:
            for task_id in self._tasks:
                record = self._read_record(db, task_id)
                if record.status != TaskStatus.RUNNING:
                    continue
                old_status, old_attempts = record.status, record.attempts
                record.status = TaskStatus.FAILED
                record.result = "服务重启中断，请人工检查后重试"
                record.history.append("recovered_after_restart")
                self._save(
                    db,
                    record,
                    "recovered_after_restart",
                    record.result,
                    expected_status=old_status,
                    expected_attempts=old_attempts,
                )
                recovered.append(task_id)
        return recovered

    # ------------------------------------------------------------------
    # Read-only views
    # ------------------------------------------------------------------

    @property
    def records(self) -> dict[str, TaskRecord]:
        return self._read_records()

    def events(self, task_id: str | None = None) -> list[dict[str, Any]]:
        db = sqlite3.connect(self._db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if task_id is None:
                rows = db.execute(
                    "SELECT task_id,event,detail,created_at FROM task_events ORDER BY event_id"
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT task_id,event,detail,created_at FROM task_events "
                    "WHERE task_id=? ORDER BY event_id",
                    (task_id,),
                ).fetchall()
        finally:
            db.close()
        return [dict(row) for row in rows]

    def record_retest(self, task_id: str, verdict: str, note: str, reply: str = "") -> None:
        if verdict not in {"untested", "passed", "failed"}:
            raise PlanError("复验结果无效")
        with self._transaction() as db:
            if self._read_record(db, task_id).status != TaskStatus.DONE:
                raise PlanError("只有已完成的任务可以补录复验")
            detail = json.dumps({"verdict": verdict, "note": note, "reply": reply}, ensure_ascii=False)
            self._event(db, task_id, "manual_retest", detail)

    def ready_tasks(self) -> list[str]:
        self.refresh_ready()
        records = self._read_records()
        return [
            task_id
            for task_id in self._tasks
            if records[task_id].status == TaskStatus.READY
        ]

    def artifact_prerequisites(self, task_id: str) -> list[TaskRecord]:
        records = self.records
        pending = list(self._tasks[task_id]["depends_on"])
        visited = set()
        prerequisites = []
        while pending:
            dependency = pending.pop()
            if dependency in visited:
                continue
            visited.add(dependency)
            task = self._tasks[dependency]
            pending.extend(task["depends_on"])
            if task["type"] != "human":
                prerequisites.append(records[dependency])
        return prerequisites

    # ------------------------------------------------------------------
    # State transitions
    # ------------------------------------------------------------------

    def start(self, task_id: str) -> None:
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.READY:
                raise PlanError(f"任务 {task_id} 当前不可启动：{record.status}")
            if not self._dependencies_done(db, task_id):
                raise PlanError(f"任务 {task_id} 的前置任务尚未完成")
            old_status, old_attempts = record.status, record.attempts
            record.status = TaskStatus.RUNNING
            record.attempts += 1
            record.history.append("started")
            self._save(
                db,
                record,
                "started",
                expected_status=old_status,
                expected_attempts=old_attempts,
            )

    def fail(self, task_id: str, reason: str) -> None:
        if not reason.strip():
            raise PlanError("失败原因不能为空")
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.RUNNING:
                raise PlanError(f"任务 {task_id} 不在运行状态")
            old_status, old_attempts = record.status, record.attempts
            record.status = TaskStatus.FAILED
            record.result = reason.strip()
            record.history.append("execution_failed")
            self._save(
                db,
                record,
                "execution_failed",
                record.result,
                expected_status=old_status,
                expected_attempts=old_attempts,
            )

    def submit_result(self, task_id: str, result: str) -> None:
        if not result.strip():
            raise PlanError("提交结果不能为空")
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.RUNNING:
                raise PlanError(f"任务 {task_id} 不在运行状态")
            old_status, old_attempts = record.status, record.attempts
            record.result = result.strip()
            record.status = TaskStatus.AWAITING_ACCEPTANCE
            record.history.append("result_submitted")
            self._save(
                db,
                record,
                "result_submitted",
                record.result,
                expected_status=old_status,
                expected_attempts=old_attempts,
            )

    def verify_trial_artifact(self, task_id: str) -> None:
        if not self.trial or self._tasks[task_id]["type"] == "human":
            raise PlanError("自动产物校验仅适用于试跑中的非人工任务")
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.AWAITING_ACCEPTANCE:
                raise PlanError(f"{task_id} 没有待校验产物")
            self._verify_evidence(self._tasks[task_id], record.result)
            record.status = TaskStatus.ARTIFACT_VERIFIED
            record.history.append("artifact_verified")
            self._save(
                db, record, "artifact_verified", record.result,
                expected_status=TaskStatus.AWAITING_ACCEPTANCE, expected_attempts=record.attempts,
            )
            self._refresh_ready_db(db)

    def verify_trial_checkpoint(self) -> None:
        if not self.trial:
            raise PlanError("试跑断点需要专用状态库")
        for record in self.records.values():
            if record.status == TaskStatus.ARTIFACT_VERIFIED:
                try:
                    self._verify_evidence(self._tasks[record.task_id], record.result)
                except PlanError as exc:
                    raise PlanError(f"{record.task_id} 的断点产物校验失败：{exc}") from exc

    def accept(
        self,
        task_id: str,
        reviewer: str,
        human_evidence: str | None = None,
    ) -> None:
        """Record human acceptance only after checking the evidence file.

        For code/test/doc tasks the submitted result must be an evidence JSON
        file listing exactly the task outputs and their SHA-256 hashes.  Any
        missing, changed or extra artifact rejects acceptance.  Human tasks
        require an explicit evidence description instead of a generated file.
        """
        if self.trial:
            raise PlanError("试跑产物不能签收，请使用正式运行")
        if not reviewer.strip():
            raise PlanError("验收人不能为空")
        if not (human_evidence and human_evidence.strip()):
            raise PlanError("验收必须填写验收说明或证据")
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.AWAITING_ACCEPTANCE:
                raise PlanError(f"任务 {task_id} 当前没有待验收结果")
            task = self._tasks[task_id]
            if task["type"] != "human":
                self._verify_evidence(task, record.result)
            old_status, old_attempts = record.status, record.attempts
            record.status = TaskStatus.DONE
            record.history.append(f"accepted_by:{reviewer.strip()}")
            self._save(
                db,
                record,
                "accepted",
                f"{reviewer.strip()}: {human_evidence.strip()}",
                expected_status=old_status,
                expected_attempts=old_attempts,
            )
            self._refresh_ready_db(db)

    def reject(self, task_id: str, reviewer: str, reason: str) -> None:
        if not reviewer.strip() or not reason.strip():
            raise PlanError("退回时必须填写验收人和原因")
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.AWAITING_ACCEPTANCE:
                raise PlanError(f"任务 {task_id} 当前没有待验收结果")
            old_status, old_attempts = record.status, record.attempts
            record.status = TaskStatus.FAILED
            record.result = reason.strip()
            record.history.append(f"rejected_by:{reviewer.strip()}:{reason.strip()}")
            self._save(
                db,
                record,
                "rejected",
                f"{reviewer.strip()}: {reason.strip()}",
                expected_status=old_status,
                expected_attempts=old_attempts,
            )

    def retry(self, task_id: str) -> None:
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.FAILED:
                raise PlanError(f"任务 {task_id} 不是失败状态，不能重试")
            old_status, old_attempts = record.status, record.attempts
            record.status = (
                TaskStatus.READY
                if self._dependencies_done(db, task_id)
                else TaskStatus.BLOCKED
            )
            record.history.append("retry_requested")
            self._save(
                db,
                record,
                "retry_requested",
                expected_status=old_status,
                expected_attempts=old_attempts,
            )
            self._refresh_ready_db(db)

    def pause(self, task_id: str, reason: str) -> None:
        if not reason.strip():
            raise PlanError("暂停原因不能为空")
        allowed = {
            TaskStatus.READY,
            TaskStatus.BLOCKED,
            TaskStatus.FAILED,
            TaskStatus.RUNNING,
        }
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status not in allowed:
                raise PlanError(f"任务 {task_id} 当前不能暂停：{record.status}")
            old_status, old_attempts = record.status, record.attempts
            record.status = TaskStatus.PAUSED
            record.history.append(f"paused:{reason.strip()}")
            self._save(
                db,
                record,
                "paused",
                reason.strip(),
                expected_status=old_status,
                expected_attempts=old_attempts,
            )

    def resume(self, task_id: str, approver: str) -> None:
        if not approver.strip():
            raise PlanError("恢复审批人不能为空")
        with self._transaction() as db:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.PAUSED:
                raise PlanError(f"任务 {task_id} 当前未暂停")
            old_status, old_attempts = record.status, record.attempts
            record.status = (
                TaskStatus.READY
                if self._dependencies_done(db, task_id)
                else TaskStatus.BLOCKED
            )
            record.history.append(f"resumed_by:{approver.strip()}")
            self._save(
                db,
                record,
                "resumed",
                approver.strip(),
                expected_status=old_status,
                expected_attempts=old_attempts,
            )
            self._refresh_ready_db(db)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _save(
        self,
        db: sqlite3.Connection,
        record: TaskRecord,
        event: str,
        detail: str | None = None,
        *,
        expected_status: TaskStatus,
        expected_attempts: int,
    ) -> None:
        cursor = db.execute(
            """UPDATE task_state SET status=?, attempts=?, result=?, history_json=?
            WHERE task_id=? AND status=? AND attempts=?""",
            (
                record.status.value,
                record.attempts,
                record.result,
                json.dumps(record.history, ensure_ascii=False),
                record.task_id,
                expected_status.value,
                expected_attempts,
            ),
        )
        if cursor.rowcount != 1:
            raise PlanError(
                f"任务 {record.task_id} 状态已被其他操作更新，请刷新后重试"
            )
        self._event(db, record.task_id, event, detail)

    @staticmethod
    def _event(
        db: sqlite3.Connection,
        task_id: str,
        event: str,
        detail: str | None,
    ) -> None:
        db.execute(
            "INSERT INTO task_events(task_id,event,detail) VALUES (?,?,?)",
            (task_id, event, detail),
        )

    def _dependencies_done(self, db: sqlite3.Connection, task_id: str) -> bool:
        completed = {TaskStatus.DONE}
        if self.trial:
            completed.add(TaskStatus.ARTIFACT_VERIFIED)
        for dependency in self._tasks[task_id]["depends_on"]:
            if self._read_record(db, dependency).status not in completed:
                return False
        return True

    def _refresh_ready_db(self, db: sqlite3.Connection) -> list[str]:
        changed: list[str] = []
        for task_id in self._tasks:
            record = self._read_record(db, task_id)
            if record.status != TaskStatus.BLOCKED:
                continue
            if not self._dependencies_done(db, task_id):
                continue
            old_status, old_attempts = record.status, record.attempts
            record.status = TaskStatus.READY
            record.history.append("dependencies_satisfied")
            self._save(
                db,
                record,
                "ready",
                expected_status=old_status,
                expected_attempts=old_attempts,
            )
            changed.append(task_id)
        return changed

    def refresh_ready(self) -> list[str]:
        with self._transaction() as db:
            return self._refresh_ready_db(db)

    @staticmethod
    def _verify_evidence(task: dict[str, Any], result: str | None) -> None:
        if not result or not result.strip():
            raise PlanError("缺少验收证据文件")
        evidence_path = Path(result)
        if not evidence_path.is_file():
            raise PlanError(f"验收证据文件不存在：{result}")
        try:
            evidence = json.loads(evidence_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PlanError(f"验收证据无法读取：{exc}") from exc
        if not isinstance(evidence, dict):
            raise PlanError("验收证据必须是 JSON 对象")
        if evidence.get("task") != task["id"]:
            raise PlanError("验收证据与任务编号不一致")
        outputs = list(task["outputs"])
        files = evidence.get("files")
        if not isinstance(files, list) or not all(isinstance(f, str) for f in files) or len(files) != len(outputs) or set(files) != set(outputs):
            raise PlanError(
                f"验收证据文件集合与任务 outputs 不一致：期望 {sorted(outputs)}，"
                f"实际 {files!r}"
            )
        hashes = evidence.get("sha256")
        if not isinstance(hashes, dict) or set(hashes) != set(outputs):
            raise PlanError("验收证据缺少完整的 sha256 校验")
        root = evidence_path.parent.resolve()
        for relative in outputs:
            expected = hashes.get(relative)
            source = (evidence_path.parent / relative).resolve()
            if not source.is_relative_to(root):
                raise PlanError(f"验收产物路径越界：{relative}")
            if not source.is_file():
                raise PlanError(f"验收产物不存在：{relative}")
            actual = hashlib.sha256(source.read_bytes()).hexdigest()
            if not isinstance(expected, str) or actual != expected:
                raise PlanError(f"产物已变更，需重新检查：{relative}")

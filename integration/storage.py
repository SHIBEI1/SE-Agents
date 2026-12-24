from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from itertools import count
from pathlib import Path
from uuid import uuid4

from integration.budgets import (
    BUILD_TASKS,
    PHASE_LABELS,
    PHASE_TASKS,
    TASK_PHASE,
    specification_ceiling,
)
from integration.context_budget import cached_tokens
from integration.presentation import STAGES, STATUS
from integration.schemas import Blackboard, BudgetPhase, DeliberationPause, RunConfig, canonical
from integration.secret_guard import redact_secrets


class BudgetLimit(RuntimeError):
    def __init__(self, message: str, pause: DeliberationPause):
        super().__init__(message)
        self.pause = pause


class Cancelled(RuntimeError):
    pass


def suggested_name(idea: str) -> str:
    line = next((line.strip(" #>*-\t") for line in idea.splitlines() if line.strip(" #>*-\t")), "")
    title = " ".join(line.split()).strip("。！？.!?")
    return title[:28] + ("…" if len(title) > 28 else "") if title else "未命名任务"


class Store:
    def __init__(self, path: Path):
        self.path = path.resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, created REAL NOT NULL, config TEXT NOT NULL,
                    status TEXT NOT NULL, stage TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
                    cancel INTEGER NOT NULL DEFAULT 0, elapsed REAL NOT NULL DEFAULT 0,
                    started REAL, error TEXT, name TEXT
                );
                CREATE TABLE IF NOT EXISTS revisions (
                    run_id TEXT REFERENCES runs(id), revision INTEGER, base INTEGER,
                    stage TEXT NOT NULL, board TEXT NOT NULL,
                    PRIMARY KEY (run_id, revision), UNIQUE (run_id, base, stage)
                );
                CREATE TABLE IF NOT EXISTS calls (
                    id INTEGER PRIMARY KEY, run_id TEXT REFERENCES runs(id),
                    task TEXT NOT NULL, role TEXT NOT NULL, input_hash TEXT NOT NULL,
                    prompt_hash TEXT NOT NULL, reserved INTEGER NOT NULL,
                    tokens INTEGER, usage TEXT, status TEXT NOT NULL, elapsed REAL
                );
                CREATE INDEX IF NOT EXISTS calls_run ON calls(run_id);
                CREATE TABLE IF NOT EXISTS task_results (
                    run_id TEXT REFERENCES runs(id), task TEXT, payload TEXT NOT NULL,
                    PRIMARY KEY (run_id, task)
                );
                CREATE TABLE IF NOT EXISTS call_receipts (
                    call_id INTEGER PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE,
                    payload TEXT NOT NULL, tokens INTEGER, usage TEXT, elapsed REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deleted_checkpoints (run_id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS activities (
                    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    created REAL NOT NULL, detail TEXT NOT NULL, elapsed REAL,
                    stage TEXT, kind TEXT, state TEXT, subject TEXT
                );
                CREATE INDEX IF NOT EXISTS activities_run ON activities(run_id, id);
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    kind TEXT NOT NULL, request_id TEXT NOT NULL, content TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS chat_messages_run ON chat_messages(run_id, id);
                CREATE UNIQUE INDEX IF NOT EXISTS chat_question_once
                ON chat_messages(run_id, request_id) WHERE kind='question';
            """)
        with self.connect(write=True) as db:
            columns = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
            if "name" not in columns:
                db.execute("ALTER TABLE runs ADD COLUMN name TEXT")
            call_columns = {row["name"] for row in db.execute("PRAGMA table_info(calls)")}
            if "cached_tokens" not in call_columns:
                db.execute("ALTER TABLE calls ADD COLUMN cached_tokens INTEGER NOT NULL DEFAULT 0")
                for row in db.execute("SELECT id,usage FROM calls WHERE usage IS NOT NULL"):
                    db.execute("UPDATE calls SET cached_tokens=? WHERE id=?",
                               (cached_tokens(json.loads(row["usage"])), row["id"]))
            if "model" not in call_columns:
                db.execute("ALTER TABLE calls ADD COLUMN model TEXT")
            if "diagnostic" not in call_columns:
                db.execute("ALTER TABLE calls ADD COLUMN diagnostic TEXT")
            activity_columns = {row["name"] for row in db.execute("PRAGMA table_info(activities)")}
            for column in ("stage", "kind", "state", "subject"):
                if column not in activity_columns:
                    db.execute(f"ALTER TABLE activities ADD COLUMN {column} TEXT")
            for column in ("started_at", "finished_at", "span_id", "subject"):
                if column not in call_columns:
                    dtype = "REAL" if column.endswith("_at") else "TEXT"
                    db.execute(f"ALTER TABLE calls ADD COLUMN {column} {dtype}")
            for column in ("span_id", "parent_span_id", "revision", "metadata"):
                if column not in activity_columns:
                    dtype = "INTEGER" if column == "revision" else "TEXT"
                    db.execute(f"ALTER TABLE activities ADD COLUMN {column} {dtype}")
            unnamed = db.execute(
                """SELECT runs.id, revisions.board FROM runs JOIN revisions
                   ON revisions.run_id=runs.id AND revisions.revision=0
                   WHERE runs.name IS NULL ORDER BY runs.created, runs.id"""
            ).fetchall()
            for row in unnamed:
                idea = Blackboard.model_validate_json(row["board"]).idea
                name = self.unique_name(db, suggested_name(idea))
                db.execute("UPDATE runs SET name=? WHERE id=?", (name, row["id"]))
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS runs_name ON runs(name)")

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        return db

    @staticmethod
    def _transient(exc: sqlite3.OperationalError) -> bool:
        message = str(exc).lower()
        return "locked" in message or "readonly" in message

    @contextmanager
    def connect(self, *, write: bool = False):
        db = self._open()
        try:
            if write:
                # WAL 模式下 Windows 并发写偶发 “readonly database / database is locked”：
                # 这是 -shm 映射被并发重建时的瞬时状态；重建连接并退避重试即可恢复。
                for attempt in range(10):
                    try:
                        db.execute("BEGIN IMMEDIATE")
                        break
                    except sqlite3.OperationalError as exc:
                        if not self._transient(exc) or attempt == 9:
                            raise
                        db.close()
                        time.sleep(min(0.05 * 2 ** attempt, 1.0))
                        db = self._open()
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def unique_name(db: sqlite3.Connection, name: str) -> str:
        candidate = name
        for number in count(2):
            if not db.execute("SELECT 1 FROM runs WHERE name=?", (candidate,)).fetchone():
                return candidate
            suffix = f"（{number}）"
            candidate = name[: 60 - len(suffix)] + suffix

    def create(self, board: Blackboard, config: RunConfig, name: str = "") -> str:
        run_id = uuid4().hex[:12]
        title = name.strip() or suggested_name(board.idea)
        if len(title) > 60:
            raise ValueError("任务名称最多 60 个字符。")
        with self.connect(write=True) as db:
            db.execute(
                """INSERT INTO runs(id, created, config, status, stage, name)
                   VALUES(?, ?, ?, 'queued', 'frame', ?)""",
                (run_id, time.time(), config.model_dump_json(), self.unique_name(db, title)),
            )
            db.execute(
                "INSERT INTO revisions VALUES(?, 0, -1, 'input', ?)",
                (run_id, board.model_dump_json()),
            )
        return run_id

    def run(self, run_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("找不到该任务。")
        run = dict(row)
        run["execution_status"] = {
            "waiting_input": "WAITING_HUMAN", "partial": "PAUSED", "interrupted": "PAUSED",
            "completed": "COMPLETED", "failed": "FAILED", "cancelled": "CANCELLED",
        }.get(run["status"], "RUNNING")
        if run["status"] == "partial":
            board = self.board(run_id, run["revision"])
            f = board.deliberation.funnel_state if board.deliberation else None
            if f and any(issue.blocking for issue in f.issues) and not board.deliberation.pause:
                run["execution_status"] = "FAILED"
        return run

    def list_runs(self) -> list[dict]:
        with self.connect() as db:
            return [
                dict(row) for row in db.execute("SELECT * FROM runs ORDER BY created DESC, id DESC")
            ]

    def latest_project_build(self, source_id: str, source_revision: int) -> dict | None:
        with self.connect() as db:
            row = db.execute(
                """SELECT runs.* FROM runs
                   JOIN revisions ON revisions.run_id=runs.id AND revisions.revision=0
                   WHERE json_extract(revisions.board, '$.project_build.source_run_id')=?
                     AND json_extract(revisions.board, '$.project_build.source_revision')=?
                   ORDER BY runs.created DESC, runs.id DESC LIMIT 1""",
                (source_id, source_revision),
            ).fetchone()
        return dict(row) if row else None

    def rename(self, run_id: str, name: str) -> None:
        name = name.strip()
        if not 1 <= len(name) <= 60:
            raise ValueError("任务名称须为 1 到 60 个字符。")
        with self.connect(write=True) as db:
            if db.execute("SELECT 1 FROM runs WHERE name=? AND id<>?", (name, run_id)).fetchone():
                raise ValueError("已有同名任务，请换一个名称。")
            if not db.execute("UPDATE runs SET name=? WHERE id=?", (name, run_id)).rowcount:
                raise ValueError("找不到该任务。")

    def delete(self, run_id: str) -> None:
        with self.connect(write=True) as db:
            row = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise ValueError("找不到该任务。")
            if row["status"] == "running":
                raise ValueError("请先停止任务，再删除。")
            db.execute("DELETE FROM chat_messages WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM activities WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM task_results WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM calls WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM revisions WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM runs WHERE id=?", (run_id,))
            db.execute("INSERT OR IGNORE INTO deleted_checkpoints VALUES(?)", (run_id,))

    def add_chat_message(self, run_id: str, request_id: str, kind: str, content: str) -> None:
        with self.connect(write=True) as db:
            db.execute(
                """INSERT INTO chat_messages(run_id, request_id, kind, content)
                   VALUES(?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                (run_id, request_id, kind, content),
            )

    def chat_messages(self, run_id: str) -> list[dict]:
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT request_id, kind, content FROM chat_messages
                   WHERE run_id=? ORDER BY id""",
                    (run_id,),
                )
            ]

    def pending_checkpoint_deletions(self) -> list[str]:
        with self.connect() as db:
            return [row["run_id"] for row in db.execute("SELECT run_id FROM deleted_checkpoints")]

    def checkpoint_deleted(self, run_id: str) -> None:
        with self.connect(write=True) as db:
            db.execute("DELETE FROM deleted_checkpoints WHERE run_id=?", (run_id,))

    def board(self, run_id: str, revision: int | None = None) -> Blackboard:
        with self.connect() as db:
            row = db.execute(
                """SELECT board FROM revisions WHERE run_id=?
                   AND revision=COALESCE(?, (SELECT revision FROM runs WHERE id=?))""",
                (run_id, revision, run_id),
            ).fetchone()
        if row is None:
            raise ValueError("找不到该黑板版本。")
        return Blackboard.model_validate_json(row["board"])

    def publish(
        self, run_id: str, base: int, stage: str, board: Blackboard, *, finish_partial: bool = False,
    ) -> int:
        with self.connect(write=True) as db:
            old = db.execute(
                "SELECT revision FROM revisions WHERE run_id=? AND base=? AND stage=?",
                (run_id, base, stage),
            ).fetchone()
            if old:
                return old["revision"]
            row = db.execute("SELECT revision, cancel FROM runs WHERE id=?", (run_id,)).fetchone()
            if row["cancel"]:
                raise Cancelled()
            latest = row["revision"]
            if latest != base and self._before_budget_snapshots(db, run_id, latest) != base:
                raise RuntimeError("黑板版本冲突。")
            revision = latest + 1
            db.execute(
                "INSERT INTO revisions VALUES(?, ?, ?, ?, ?)",
                (run_id, revision, base, stage, board.model_dump_json()),
            )
            db.execute("UPDATE runs SET revision=? WHERE id=?", (revision, run_id))
            if finish_partial:
                self._finish(db, run_id, "partial")
            return revision

    @staticmethod
    def _before_budget_snapshots(db: sqlite3.Connection, run_id: str, revision: int) -> int:
        while row := db.execute(
            "SELECT base FROM revisions WHERE run_id=? AND revision=? AND stage='budget'",
            (run_id, revision),
        ).fetchone():
            if row["base"] >= revision:
                raise RuntimeError("找不到预算停机前的黑板版本。")
            revision = row["base"]
        return revision

    def budget_checkpoint_revision(self, run_id: str, revision: int) -> int:
        with self.connect() as db:
            return self._before_budget_snapshots(db, run_id, revision)

    def prepare_retry(self, run_id, revision, previous_config, task, limit, note="", model="", expand=False,
                      *, stream=False, timeout=300):
        config = RunConfig.model_validate_json(previous_config)
        base = task.partition(":manual-")[0]
        updated = RunConfig.model_validate({
            **config.model_dump(), "recovery_task": base, "recovery_id": uuid4().hex,
            "recovery_stream": stream, "recovery_timeout": timeout,
            "recovery_expand": expand, "recovery_limit": limit, "recovery_note": note.strip(), "recovery_model": model.strip(),
        })
        with self.connect(write=True) as db:
            changed = db.execute(
                "UPDATE runs SET config=? WHERE id=? AND revision=? AND config=? "
                "AND status='failed' AND cancel=0 AND EXISTS (SELECT 1 FROM calls "
                "WHERE run_id=runs.id AND task=? AND status IN ('invalid_output','unknown','rejected'))",
                (updated.model_dump_json(), run_id, revision, previous_config, task),
            ).rowcount
            if not changed:
                raise ValueError("任务已更新，请刷新后再试。")
            self._event(db, run_id, f"人工重试 {base.split(':')[0]}，单次上限 {limit} Token", kind="budget")

    def update_budget(self, run_id: str, revision: int, config: RunConfig, detail: str) -> None:
        with self.connect(write=True) as db:
            changed = db.execute(
                "UPDATE runs SET config=? WHERE id=? AND revision=? AND status='partial' AND cancel=0",
                (config.model_dump_json(), run_id, revision),
            ).rowcount
            if not changed:
                raise ValueError("任务状态已更新，请刷新后再尝试调整预算。")
            self._event(db, run_id, detail, kind="budget")

    @staticmethod
    def _stage_span(db, run_id):
        row = db.execute(
            "SELECT span_id FROM activities WHERE run_id=? AND kind='stage' ORDER BY id DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        return row["span_id"] if row else None

    @staticmethod
    def _event(db, run_id, detail, elapsed=None, *, kind=None, state=None, subject=None,
               span_id=None, parent_span_id=None, metadata=None):
        if kind != "stage" and parent_span_id is None:
            parent_span_id = Store._stage_span(db, run_id)
        db.execute(
            """INSERT INTO activities(run_id,created,detail,elapsed,stage,kind,state,subject,
                                      span_id,parent_span_id,revision,metadata)
               SELECT id,?,?,?,stage,?,?,?,?,?,revision,? FROM runs WHERE id=?""",
            (time.time(), redact_secrets(detail), elapsed, kind, state, redact_secrets(subject),
             span_id or uuid4().hex, parent_span_id, redact_secrets(canonical(metadata or {})), run_id),
        )

    def set_stage(self, run_id: str, stage: str, *, metadata: dict | None = None,
                  span_id: str | None = None, parent_span_id: str | None = None) -> None:
        with self.connect(write=True) as db:
            changed = db.execute(
                "UPDATE runs SET stage=? WHERE id=? AND stage<>?", (stage, run_id, stage)
            ).rowcount
            if changed or span_id or not self._stage_span(db, run_id):
                self._event(db, run_id, STAGES.get(stage, stage), kind="stage", state="started",
                            span_id=span_id, parent_span_id=parent_span_id, metadata=metadata)

    def activity(
        self, run_id: str, detail: str, elapsed: float | None = None, *,
        kind: str | None = None, state: str | None = None, subject: str | None = None,
        span_id: str | None = None, parent_span_id: str | None = None, metadata: dict | None = None,
        checkpoint: tuple[str, str] | None = None,
    ) -> None:
        with self.connect(write=True) as db:
            if checkpoint:
                db.execute(
                    """INSERT INTO task_results VALUES(?, ?, ?)
                       ON CONFLICT(run_id, task) DO UPDATE SET payload=excluded.payload""",
                    (run_id, *checkpoint),
                )
            self._event(db, run_id, detail, elapsed, kind=kind, state=state, subject=subject,
                        span_id=span_id, parent_span_id=parent_span_id, metadata=metadata)

    def live_spec_progress(self, run_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT a.detail FROM activities a JOIN calls c ON c.run_id=a.run_id "
                "AND a.subject=CAST(c.id AS TEXT) WHERE a.run_id=? AND a.kind='spec_progress' "
                "AND c.status='pending' ORDER BY a.id DESC LIMIT 1", (run_id,),
            ).fetchone()
            return row["detail"] if row else None

    def activities(self, run_id: str) -> list[dict]:
        with self.connect() as db:
            return [
                dict(row, metadata=json.loads(row["metadata"] or "{}"))
                for row in db.execute(
                    """SELECT created, detail, elapsed, stage, kind, state, subject,
                              span_id, parent_span_id, revision, metadata
                       FROM activities WHERE run_id=? ORDER BY id""",
                    (run_id,),
                )
            ]

    def request_cancel(self, run_id: str) -> None:
        with self.connect(write=True) as db:
            changed = db.execute(
                """UPDATE runs SET cancel=1,
                   status=CASE WHEN status='running' THEN status ELSE 'cancelled' END
                   WHERE id=? AND cancel=0 AND status IN ('queued', 'running', 'waiting_input', 'interrupted')""",
                (run_id,),
            ).rowcount
            if changed:
                self._build_status_event(db, run_id, "cancel_requested", "已请求停止项目构建")

    @staticmethod
    def _build_status_event(
        db: sqlite3.Connection, run_id: str, status: str, detail: str,
    ) -> None:
        build = db.execute(
            """SELECT 1 FROM revisions WHERE run_id=? AND revision=0
               AND json_type(board, '$.project_build')='object'""", (run_id,),
        ).fetchone()
        if build or status == "waiting_input":
            Store._event(db, run_id, detail, kind="run" if build else "gate", state=status)

    def begin(self, run_id: str) -> None:
        with self.connect(write=True) as db:
            row = db.execute("SELECT cancel, status FROM runs WHERE id=?", (run_id,)).fetchone()
            if row["cancel"]:
                raise Cancelled()
            db.execute(
                "UPDATE runs SET status='running', started=?, error=NULL WHERE id=?",
                (time.time(), run_id),
            )
            detail = "开始项目构建" if row["status"] == "queued" else "继续项目构建"
            self._build_status_event(db, run_id, "running", detail)

    def recover_abandoned(self) -> None:
        # The caller holds the exclusive worker lock.
        with self.connect(write=True) as db:
            receipts = db.execute("SELECT call_id FROM call_receipts ORDER BY call_id").fetchall()
            for row in receipts:
                self._apply_receipt(db, row["call_id"])
            db.execute("UPDATE calls SET status='unknown', finished_at=? WHERE status='pending'", (time.time(),))
            for row in db.execute("SELECT id, cancel FROM runs WHERE status='running'").fetchall():
                status = "cancelled" if row["cancel"] else "interrupted"
                self._build_status_event(db, row["id"], status, "上次构建运行已中断")
            db.execute(
                """UPDATE runs SET status=CASE WHEN cancel=1 THEN 'cancelled' ELSE 'interrupted' END,
                   elapsed=elapsed+MAX(0, ?-COALESCE(started, ?)),
                   started=NULL WHERE status='running'""",
                (time.time(), time.time()),
            )

    def finish(self, run_id: str, status: str, error: str | None = None) -> None:
        with self.connect(write=True) as db:
            self._finish(db, run_id, status, error)

    @staticmethod
    def _finish(db: sqlite3.Connection, run_id: str, status: str, error: str | None = None) -> None:
        error = redact_secrets(error)
        row = db.execute("SELECT status, cancel FROM runs WHERE id=?", (run_id,)).fetchone()
        now = time.time()
        db.execute(
            """UPDATE runs SET status=CASE WHEN cancel=1 THEN 'cancelled' ELSE ? END,
               elapsed=elapsed+MAX(0, ?-COALESCE(started, ?)), started=NULL, error=? WHERE id=?""",
            (status, now, now, error, run_id),
        )
        actual_status = "cancelled" if row["cancel"] else status
        if actual_status != row["status"]:
            detail = STATUS.get(actual_status, actual_status)
            if actual_status == "completed":
                detail = "项目构建完成"
            if error:
                detail = f"{detail} · {error}"
            Store._build_status_event(db, run_id, actual_status, detail)

    def check_cancel(self, run_id: str) -> None:
        if self.run(run_id)["cancel"]:
            raise Cancelled()

    @staticmethod
    def _call_span(db, run_id, subject):
        stage = Store._stage_span(db, run_id)
        if not stage:
            name = db.execute("SELECT stage FROM runs WHERE id=?", (run_id,)).fetchone()[0]
            stage = uuid4().hex
            Store._event(db, run_id, STAGES.get(name, name), kind="stage", state="started", span_id=stage)
        file = db.execute(
            """SELECT span_id FROM activities WHERE run_id=? AND parent_span_id=? AND subject=?
               AND kind IN ('file','file_repair') AND state='running' ORDER BY id DESC LIMIT 1""",
            (run_id, stage, subject),
        ).fetchone()
        return file[0] if file else stage

    def reserve(
        self,
        run_id: str,
        task: str,
        role: str,
        input_hash: str,
        prompt_hash: str,
        estimate: int,
        config: RunConfig, *, model: str | None = None, subject: str | None = None,
        span_id: str | None = None,
    ) -> tuple[int, float]:
        with self.connect(write=True) as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row["cancel"]:
                raise Cancelled()
            remaining = ((config.max_seconds - row["elapsed"] - (time.time() - row["started"]))
                         if config.max_seconds is not None else float("inf"))
            if remaining <= 0:
                raise BudgetLimit("达到运行时间上限。", DeliberationPause(kind="seconds"))
            task_name = task.partition(":")[0]
            is_build_task = task_name in BUILD_TASKS
            usage = self._usage(db, run_id, BUILD_TASKS, exclude=not is_build_task)
            max_calls = config.build_max_calls if is_build_task else config.max_calls
            max_tokens = config.build_max_tokens if is_build_task else config.max_tokens
            if max_calls is not None and usage["n"] >= max_calls:
                raise BudgetLimit("达到模型请求次数上限。", DeliberationPause(kind="calls"))
            if max_tokens is not None and usage["tokens"] + estimate > max_tokens:
                raise BudgetLimit(
                    "剩余 Token 预算不足以启动下一次请求。", DeliberationPause(kind="tokens"),
                )
            phase = TASK_PHASE.get(task_name)
            if config.decision_policy and phase in {"problem", "exploration", "negotiation", "trade_study"}:
                final_tasks = ("score", "signoff", "revise", "hard_block_review")
                if task_name == "score":
                    signed = self._usage(db, run_id, ("signoff",))
                    protected = max(0, config.validation_reserve_calls - signed["n"])
                    if config.max_calls is not None and usage["n"] + 1 + protected > config.max_calls:
                        raise BudgetLimit("剩余调用额度留给必要签署。", DeliberationPause(kind="calls"))
                    protected_tokens = max(
                        0, int((config.max_tokens or 0) * config.validation_reserve_fraction) - signed["tokens"],
                    )
                    if config.max_tokens is not None and usage["tokens"] + estimate + protected_tokens > config.max_tokens:
                        raise BudgetLimit("剩余 Token 额度留给必要签署。", DeliberationPause(kind="tokens"))
                elif task_name not in final_tasks:
                    used = self._usage(db, run_id, final_tasks)
                    # Preserve first-pass scoring and final validation while discussion is running.
                    required_calls = config.validation_reserve_calls + (4 if task_name != "score_feedback" else 0)
                    protected_calls = max(0, required_calls - used["n"])
                    protected_tokens = max(
                        0, int((config.max_tokens or 0) * config.validation_reserve_fraction) - used["tokens"],
                    )
                    if config.max_calls is not None and usage["n"] + 1 + protected_calls > config.max_calls:
                        raise BudgetLimit("剩余调用额度留给候选评分与签署。", DeliberationPause(kind="calls"))
                    if config.max_tokens is not None and usage["tokens"] + estimate + protected_tokens > config.max_tokens:
                        raise BudgetLimit("剩余 Token 额度留给候选评分与签署。", DeliberationPause(kind="tokens"))
            if config.uses_funnel and phase in {"problem", "exploration", "negotiation", "trade_study", "refinement"}:
                reserved = int((config.max_tokens or 0) * config.validation_reserve_fraction)
                if config.max_tokens is not None and usage["tokens"] + estimate + reserved > config.max_tokens:
                    raise BudgetLimit("剩余 Token 额度留给规格生成与验证。", DeliberationPause(kind="tokens"))
            phases = [TASK_PHASE[task_name]] if task_name in TASK_PHASE else []
            if task_name in PHASE_TASKS["recommendation"]:
                phases.append("recommendation")
            for phase in phases:
                if not (limit := config.stage_budgets.get(phase)):
                    continue
                stage = self._usage(db, run_id, PHASE_TASKS[phase])
                if limit.max_calls is not None and stage["n"] >= limit.max_calls:
                    raise BudgetLimit(
                        f"{PHASE_LABELS[phase]}阶段的模型请求次数已达上限。",
                        DeliberationPause(kind="calls", phase=phase),
                    )
                ceiling = limit.max_tokens
                if phase == "specification" and limit.use_unspent_tokens and ceiling and config.max_tokens:
                    ceiling = specification_ceiling(
                        config.max_tokens, config.validation_reserve_fraction,
                        usage["tokens"] - stage["tokens"], ceiling,
                    )
                if ceiling is not None and stage["tokens"] + estimate > ceiling:
                    raise BudgetLimit(
                        f"{PHASE_LABELS[phase]}阶段剩余 Token 预算不足。",
                        DeliberationPause(kind="tokens", phase=phase),
                    )
            cursor = db.execute(
                """INSERT INTO calls(run_id, task, role, input_hash, prompt_hash, reserved, status, model,
                                    started_at, span_id, subject)
                   VALUES(?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)""",
                (run_id, task, role, input_hash, prompt_hash, estimate, redact_secrets(model or config.model),
                 time.time(), span_id or self._call_span(db, run_id, subject), redact_secrets(subject or task_name)),
            )
            request_limit = config.project_file_timeout_seconds if task_name == "project_file" else 120
            if task_name == "requirements_spec":
                request_limit = config.recovery_timeout if ":manual-" in task else 300
            return int(cursor.lastrowid), min(request_limit, remaining)

    @staticmethod
    def _usage(db: sqlite3.Connection, run_id: str, tasks: tuple[str, ...] = (), *, exclude=False) -> sqlite3.Row:
        query = (
            "SELECT COUNT(*) n, COALESCE(SUM(COALESCE(tokens, reserved)), 0) tokens"
            " FROM calls WHERE run_id=? AND status<>'cached'"
        )
        if tasks:
            placeholders = ", ".join("?" for _ in tasks)
            operator = "NOT IN" if exclude else "IN"
            query += f" AND substr(task, 1, instr(task || ':', ':') - 1) {operator} ({placeholders})"
        return db.execute(query, (run_id, *tasks)).fetchone()

    def stage_token_usage(self, run_id: str, phase: BudgetPhase) -> int:
        with self.connect() as db:
            return self._usage(db, run_id, PHASE_TASKS[phase])["tokens"]

    def end_call(
        self,
        call_id: int,
        status: str,
        usage: dict | None,
        seconds: float,
        *,
        diagnostic: str | None = None,
    ) -> None:
        tokens = self._actual_tokens(usage)
        with self.connect(write=True) as db:
            db.execute(
                "UPDATE calls SET status=?, tokens=?, usage=?, elapsed=?, diagnostic=?, cached_tokens=?, finished_at=? WHERE id=?",
                (
                    status,
                    tokens,
                    redact_secrets(canonical(usage)) if usage is not None else None,
                    seconds,
                    redact_secrets(diagnostic), cached_tokens(usage), time.time(),
                    call_id,
                ),
            )

    @staticmethod
    def _actual_tokens(usage: dict | None) -> int | None:
        tokens = usage.get("total_tokens") if usage is not None else None
        return tokens if type(tokens) is int and tokens >= 0 else None

    def complete_call(self, call_id: int, payload: str, usage: dict | None, elapsed: float) -> None:
        # Persist the validated output before settling it, so a restart can replay the final transaction.
        with self.connect(write=True) as db:
            db.execute(
                "UPDATE calls SET finished_at=? WHERE id=?", (time.time(), call_id)
            )
            db.execute(
                "INSERT INTO call_receipts VALUES(?, ?, ?, ?, ?)",
                (call_id, payload, self._actual_tokens(usage), redact_secrets(canonical(usage)) if usage is not None else None,
                 elapsed),
            )
        with self.connect(write=True) as db:
            self._apply_receipt(db, call_id)

    @staticmethod
    def _apply_receipt(db: sqlite3.Connection, call_id: int) -> None:
        receipt = db.execute(
            """SELECT call_receipts.*, calls.run_id, calls.task FROM call_receipts
               JOIN calls ON calls.id=call_receipts.call_id WHERE call_id=?""",
            (call_id,),
        ).fetchone()
        if receipt is None:
            return
        db.execute(
            """UPDATE calls SET status='ok', tokens=?, usage=?, elapsed=?, diagnostic=NULL, cached_tokens=?,
                      finished_at=COALESCE(finished_at,started_at+?) WHERE id=?""",
            (receipt["tokens"], receipt["usage"], receipt["elapsed"],
             cached_tokens(json.loads(receipt["usage"] or "{}")), receipt["elapsed"], call_id),
        )
        db.execute(
            "INSERT OR IGNORE INTO task_results VALUES(?, ?, ?)",
            (receipt["run_id"], receipt["task"], receipt["payload"]),
        )
        db.execute("DELETE FROM call_receipts WHERE call_id=?", (call_id,))

    def cached(self, run_id: str, task: str) -> str | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM task_results WHERE run_id=? AND task=?",
                (run_id, task),
            ).fetchone()
        return row["payload"] if row else None

    def invalidate_cached(self, run_id: str, task: str, payload: str) -> None:
        with self.connect(write=True) as db:
            db.execute("DELETE FROM task_results WHERE run_id=? AND task=? AND payload=?", (run_id, task, payload))

    def cache(self, run_id: str, task: str, payload: str) -> None:
        with self.connect(write=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO task_results VALUES(?, ?, ?)", (run_id, task, payload)
            )

    def cached_phase(self, run_id: str, phase: str) -> list[tuple[str, str]]:
        with self.connect() as db:
            return [
                (row["task"], row["payload"])
                for row in db.execute(
                    "SELECT task, payload FROM task_results WHERE run_id=? AND task GLOB ? ORDER BY rowid DESC",
                    (run_id, f"{phase}:*"),
                )
            ]

    def record_cached(self, run_id, task, role, input_hash, prompt_hash, *, subject=None, span_id=None):
        now = time.time()
        with self.connect(write=True) as db:
            db.execute(
                """INSERT INTO calls(run_id, task, role, input_hash, prompt_hash,
                                    reserved, tokens, elapsed, status, started_at, finished_at, span_id, subject)
                   VALUES(?, ?, ?, ?, ?, 0, 0, 0, 'cached', ?, ?, ?, ?)""",
                (run_id, task, role, input_hash, prompt_hash, now, now,
                 span_id or self._call_span(db, run_id, subject), redact_secrets(subject or role)),
            )

    def call_log(self, run_id: str, *, include_cached: bool = False) -> list[dict]:
        """Budget and retry callers count provider attempts only by default."""
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT task, role, model, input_hash, prompt_hash, tokens, usage, status, elapsed, diagnostic, cached_tokens,
                          started_at, finished_at, span_id, subject
                   FROM calls WHERE run_id=? AND (? OR status<>'cached') ORDER BY id""",
                    (run_id, include_cached),
                )
            ]

    def stage_metrics(self, run_id: str, *, by_role: bool = False) -> dict:
        """Aggregate persisted receipts, including failed attempts, across all resumes."""
        metrics = {}
        seen = set()
        for call in self.call_log(run_id):
            task = call["task"]
            stage = task.partition(":")[0]
            phase = call["role"] if by_role else TASK_PHASE.get(stage, "planning")
            row = metrics.setdefault(phase, dict(calls=0, cached_tokens=0, input_tokens=0, output_tokens=0,
                                                 tokens=0, elapsed=0, retries=0, unmetered=0))
            usage = json.loads(call["usage"] or "{}")
            row["cached_tokens"] += call["cached_tokens"]
            row["calls"] += 1
            row["retries"] += int(task in seen)
            row["unmetered"] += int("prompt_tokens" not in usage or "completion_tokens" not in usage)
            seen.add(task)
            row["elapsed"] = round(row["elapsed"] + (call["elapsed"] or 0), 3)
            row["tokens"] += call["tokens"] or 0
            row["input_tokens"] += usage.get("prompt_tokens") or 0
            row["output_tokens"] += usage.get("completion_tokens") or 0
        return metrics

    def revisions(self, run_id: str) -> list[dict]:
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT revision, stage FROM revisions WHERE run_id=? ORDER BY revision",
                    (run_id,),
                )
            ]

    def list_revisions(self, run_id: str) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT revision, base, stage FROM revisions WHERE run_id=? ORDER BY revision",
                (run_id,),
            )]

    def trace_bundle(self, run_id: str) -> dict:
        run = self.run(run_id)
        data = dict(run_meta=run, activities=self.activities(run_id),
                    model_calls=self.call_log(run_id, include_cached=True),
                    chat_messages=self.chat_messages(run_id),
                    revisions_summary=self.list_revisions(run_id))
        return json.loads(redact_secrets(canonical(data)))

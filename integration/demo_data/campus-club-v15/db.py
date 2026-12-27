"""SQLite 连接管理、建表与视图初始化、单写连接 busy_timeout、事务封装与只读查询辅助。

本模块只负责数据库基础设施，不包含任何业务规则。
- 统一的数据库路径解析：未设置 DB_PATH 时使用项目目录下的绝对路径 app.db。
- 连接使用 sqlite3.connect，隔离级别由显式 BEGIN IMMEDIATE 控制。
- 连接上下文管理器在 finally 中显式 close，避免 Windows 临时目录清理失败。
- 写事务依赖 SQLite 自身 BEGIN IMMEDIATE + PRAGMA busy_timeout，不使用跨 enter/exit 的 Python 锁。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

# ---------------------------------------------------------------------------
# 路径与常量
# ---------------------------------------------------------------------------

BASE_DIR: Path = Path(__file__).resolve().parent
DEFAULT_DB_PATH: Path = BASE_DIR / "app.db"
SCHEMA_FILE: Path = BASE_DIR / "schema.sql"

# 锁等待时间（毫秒）。写事务在 BEGIN IMMEDIATE 时若遇到锁等待，SQLite 会在此时间内重试。
BUSY_TIMEOUT_MS: int = 5000

# 写事务失败后的最大重试次数（针对数据库锁冲突，不改变业务语义）。
WRITE_TX_MAX_RETRIES: int = 3


class BusyError(RuntimeError):
    """写事务在重试耗尽后仍无法获取写锁。由路由层转换为 503 BUSY。"""


class SchemaError(RuntimeError):
    """数据库无法打开或建表失败。启动阶段抛出，提示运维。"""


# ---------------------------------------------------------------------------
# 路径解析
# ---------------------------------------------------------------------------


def resolve_db_path(db_path: Optional[str] = None) -> str:
    """解析数据库文件路径。

    优先级：显式参数 > 环境变量 DB_PATH > 项目目录下 app.db。
    始终返回绝对路径，避免在不同工作目录启动时读到不同库文件。
    """
    raw = db_path if db_path else os.environ.get("DB_PATH")
    if not raw:
        return str(DEFAULT_DB_PATH)
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = (BASE_DIR / p).resolve()
    return str(p)


# ---------------------------------------------------------------------------
# 连接管理
# ---------------------------------------------------------------------------

_setup_lock = threading.Lock()
_initialized_paths: set[str] = set()


def _configure(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")


def connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    """创建一个新的 SQLite 连接并应用 PRAGMA。"""
    path = resolve_db_path(db_path)
    parent = Path(path).parent
    if parent and not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000.0, isolation_level=None)
    except sqlite3.Error as exc:  # pragma: no cover - 基础设施错误
        raise SchemaError(f"无法打开数据库 {path}: {exc}") from exc
    _configure(conn)
    return conn


@contextmanager
def connection(db_path: Optional[str] = None) -> Iterator[sqlite3.Connection]:
    """只读/通用连接上下文，退出时显式关闭。"""
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 建表与视图初始化
# ---------------------------------------------------------------------------


def _read_schema_sql() -> str:
    if not SCHEMA_FILE.exists():
        raise SchemaError(f"缺少 schema 文件：{SCHEMA_FILE}")
    return SCHEMA_FILE.read_text(encoding="utf-8")


def init_db(db_path: Optional[str] = None) -> None:
    """初始化表、索引与视图。幂等，可重复调用。

    说明：sqlite3.executescript 会隐式提交，因此建表阶段不包裹手动事务；
    schema.sql 中的语句均使用 IF NOT EXISTS，保证重复执行安全。
    """
    path = resolve_db_path(db_path)
    sql = _read_schema_sql()
    conn = connect(path)
    try:
        conn.executescript(sql)
    except sqlite3.Error as exc:
        raise SchemaError(f"初始化数据库失败：{exc}") from exc
    finally:
        conn.close()
    with _setup_lock:
        _initialized_paths.add(path)


def ensure_initialized(db_path: Optional[str] = None) -> str:
    """返回解析后的数据库路径，并确保本进程内已完成初始化。"""
    path = resolve_db_path(db_path)
    with _setup_lock:
        already = path in _initialized_paths
    if not already:
        init_db(path)
    return path


# ---------------------------------------------------------------------------
# 事务封装
# ---------------------------------------------------------------------------


def _is_busy_error(exc: sqlite3.Error) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return True
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


@contextmanager
def write_transaction(db_path: Optional[str] = None) -> Iterator[sqlite3.Connection]:
    """写事务上下文：BEGIN IMMEDIATE → yield → COMMIT；异常时 ROLLBACK。

    锁冲突由 SQLite 内部的 busy_timeout 重试；若重试耗尽后仍失败，
    本上下文会回滚并抛出 BusyError，由调用方转换为 503 BUSY。
    """
    path = ensure_initialized(db_path)
    last_error: Optional[sqlite3.Error] = None
    for attempt in range(WRITE_TX_MAX_RETRIES):
        conn = connect(path)
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            conn.close()
            if _is_busy_error(exc) and attempt < WRITE_TX_MAX_RETRIES - 1:
                last_error = exc
                continue
            if _is_busy_error(exc):
                raise BusyError("数据库繁忙，请稍后重试") from exc
            raise
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException as exc:
            try:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            conn.close()
            if isinstance(exc, sqlite3.Error) and _is_busy_error(exc) and attempt < WRITE_TX_MAX_RETRIES - 1:
                last_error = exc
                continue
            if isinstance(exc, sqlite3.Error) and _is_busy_error(exc):
                raise BusyError("数据库繁忙，请稍后重试") from exc
            raise
        else:
            conn.close()
            return
    raise BusyError("数据库繁忙，请稍后重试") from last_error


# ---------------------------------------------------------------------------
# 只读查询辅助
# ---------------------------------------------------------------------------


def query_all(sql: str, params: Sequence[Any] = (), db_path: Optional[str] = None) -> list[sqlite3.Row]:
    """执行只读查询并返回全部行。"""
    path = ensure_initialized(db_path)
    conn = connect(path)
    try:
        cur = conn.execute(sql, tuple(params))
        return cur.fetchall()
    finally:
        conn.close()


def query_one(sql: str, params: Sequence[Any] = (), db_path: Optional[str] = None) -> Optional[sqlite3.Row]:
    """执行只读查询并返回首行，或 None。"""
    path = ensure_initialized(db_path)
    conn = connect(path)
    try:
        cur = conn.execute(sql, tuple(params))
        return cur.fetchone()
    finally:
        conn.close()


def execute(sql: str, params: Sequence[Any] = (), db_path: Optional[str] = None) -> int:
    """在写事务内执行单条写语句，返回 lastrowid。"""
    with write_transaction(db_path) as conn:
        cur = conn.execute(sql, tuple(params))
        return int(cur.lastrowid or 0)


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    """把 sqlite3.Row 转为普通 dict，便于进入 JSON 序列化与 service 层。"""
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def rows_to_dicts(rows: Sequence[sqlite3.Row]) -> list[dict[str, Any]]:
    return [{k: r[k] for k in r.keys()} for r in rows]

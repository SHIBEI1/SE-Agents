"""SQLite 数据访问层：连接、初始化、事务与只读汇总视图。

提供：
- resolve_db_path(): 解析数据库路径，默认基于项目目录绝对路径。
- init_db(): 建表、建索引、建只读视图，幂等。
- get_conn(): 打开连接并设置 busy_timeout 与外键约束，调用方负责 close。
- write_transaction(): 上下文管理器，使用 BEGIN IMMEDIATE 保护写事务，
  异常回滚，finally 关闭连接。
- read_connection(): 上下文管理器，只读查询使用，不开启写事务。

设计约束：
- 严禁使用 threading.Lock 跨事务持有；并发控制依赖 SQLite 的
  BEGIN IMMEDIATE 与 PRAGMA busy_timeout。
- 事务内禁止调用 executescript()（会隐式提交并破坏手动事务）。
- with conn: 只负责提交/回滚，不关闭连接；因此本模块的自定义上下文
  管理器必须在 finally 中显式 close，避免 Windows 临时目录清理失败。
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

# 项目根目录：db.py 所在目录的绝对路径，避免依赖当前工作目录。
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_FILENAME = "app.db"
SCHEMA_PATH = BASE_DIR / "schema.sql"

# 写锁等待毫秒数：供业务层与测试复用同一常量，不要在其它模块另行定义。
BUSY_TIMEOUT_MS = 5000

# 会话默认有效期（小时），可由环境变量覆盖；其它模块统一从此导入。
DEFAULT_SESSION_TTL_HOURS = 24

# 角色与状态取值，供 schema 校验与业务层共用。
ROLES = ("student", "club_leader", "admin")
ACTIVITY_STATUSES = ("draft", "published")
REGISTRATION_STATUSES = ("registered",)

# 内置 schema 语句：当 schema.sql 不存在时作为兜底，保证 init_db 可用。
# 与 schema.sql 保持一致；以三引号分段书写，避免长字符串拼接错误。
FALLBACK_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('student', 'club_leader', 'admin')),
        display_name TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)",
    """CREATE TABLE IF NOT EXISTS activities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL REFERENCES users(id),
        title TEXT NOT NULL,
        starts_at TEXT NOT NULL,
        location TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('draft', 'published')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        published_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_activities_owner_id ON activities(owner_id)",
    "CREATE INDEX IF NOT EXISTS idx_activities_status ON activities(status)",
    """CREATE TABLE IF NOT EXISTS registrations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        activity_id INTEGER NOT NULL REFERENCES activities(id),
        student_id INTEGER NOT NULL REFERENCES users(id),
        status TEXT NOT NULL CHECK (status IN ('registered')),
        registered_at TEXT NOT NULL,
        UNIQUE (activity_id, student_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_registrations_activity_id ON registrations(activity_id)",
    "CREATE INDEX IF NOT EXISTS idx_registrations_student_id ON registrations(student_id)",
    """CREATE VIEW IF NOT EXISTS activity_read_summary AS
        SELECT
            a.id AS id,
            a.title AS title,
            u.username AS owner_username,
            a.status AS status,
            a.starts_at AS starts_at,
            COUNT(r.id) AS registration_count
        FROM activities a
        JOIN users u ON u.id = a.owner_id
        LEFT JOIN registrations r ON r.activity_id = a.id
        GROUP BY a.id, a.title, u.username, a.status, a.starts_at""",
)


def resolve_db_path() -> Path:
    """解析数据库文件路径。

    优先使用环境变量 DB_PATH；未设置时回落到项目目录下的 app.db 绝对路径。
    若 DB_PATH 为相对路径，也按项目目录解析，避免随工作目录漂移。
    """
    raw = os.environ.get("DB_PATH", "").strip()
    if raw:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = BASE_DIR / candidate
        return candidate.resolve()
    return (BASE_DIR / DEFAULT_DB_FILENAME).resolve()


def resolve_session_ttl_hours() -> int:
    """读取会话有效期小时数，非法值回落到默认常量。"""
    raw = os.environ.get("SESSION_TTL_HOURS", "").strip()
    if raw:
        try:
            value = int(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return DEFAULT_SESSION_TTL_HOURS


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")


def get_conn() -> sqlite3.Connection:
    """打开一个 SQLite 连接并应用连接级 pragma。

    row_factory 设为 sqlite3.Row，便于按字段名访问列。
    调用方负责在 finally 中显式 close。
    """
    path = resolve_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000.0)
    conn.row_factory = sqlite3.Row
    _apply_pragmas(conn)
    return conn


@contextmanager
def read_connection() -> Iterator[sqlite3.Connection]:
    """只读查询上下文：不开启写事务，结束时关闭连接。"""
    conn = get_conn()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def write_transaction() -> Iterator[sqlite3.Connection]:
    """写事务上下文：BEGIN IMMEDIATE，成功提交，异常回滚，最后关闭连接。

    使用 SQLite 自身写锁与 busy_timeout 协调并发，不使用 Python 线程锁。
    业务层应把同一请求的校验与写入放在同一个 with 块内，确保原子性。
    """
    conn = get_conn()
    conn.isolation_level = None  # 自行控制事务边界
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        else:
            if conn.in_transaction:
                conn.execute("COMMIT")
    finally:
        conn.close()


def _statements_from_schema_file() -> tuple[str, ...]:
    """从 schema.sql 读取语句；文件缺失或为空时返回空元组。"""
    try:
        text = SCHEMA_PATH.read_text(encoding="utf-8")
    except OSError:
        return ()
    statements = []
    buffer = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buffer.append(line)
        if stripped.endswith(";"):
            statements.append("\n".join(buffer).rstrip().rstrip(";"))
            buffer = []
    tail = "\n".join(buffer).strip()
    if tail:
        statements.append(tail.rstrip(";"))
    return tuple(stmt for stmt in statements if stmt.strip())


def init_db() -> Path:
    """初始化数据库结构（幂等）。

    - 创建所需目录与数据库文件。
    - 逐条执行语句。这里不在事务中调用 executescript；
      仅使用 execute 逐条 DDL，SQLite DDL 隐式提交，但不受手工事务约束影响。
    - 返回解析后的数据库路径。
    """
    path = resolve_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    statements = _statements_from_schema_file() or FALLBACK_SCHEMA_STATEMENTS

    conn = get_conn()
    try:
        for stmt in statements:
            sql = stmt.strip()
            if not sql:
                continue
            conn.execute(sql)
        conn.commit()
    except sqlite3.Error:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()
        raise
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    return path


# 视图重建辅助：当旧版视图字段不匹配时，可用于人工排查或测试重置。
def drop_read_summary_view(conn: sqlite3.Connection) -> None:
    """删除管理员只读汇总视图（仅用于初始化/测试场景）。"""
    conn.execute("DROP VIEW IF EXISTS activity_read_summary")


def create_read_summary_view(conn: sqlite3.Connection) -> None:
    """按当前契约创建管理员只读汇总视图。"""
    conn.execute(FALLBACK_SCHEMA_STATEMENTS[-1])

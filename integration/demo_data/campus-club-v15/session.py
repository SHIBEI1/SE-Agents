"""会话创建、按 Cookie 会话校验、过期拒绝与退出删除。

本模块只负责 sessions 表的读写与过期判断，不包含 HTTP 或业务逻辑。
服务层统一返回裸 session_id 字符串，Set-Cookie 头由路由层拼装。
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from db import BusyError, connect, ensure_initialized, write_transaction
from security import SESSION_COOKIE_NAME, extract_session_id

# 会话有效期（小时），可通过环境变量 SESSION_TTL_HOURS 覆盖。
DEFAULT_SESSION_TTL_HOURS: int = 24


def _ttl_hours() -> int:
    raw = os.environ.get("SESSION_TTL_HOURS")
    if raw:
        try:
            value = int(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return DEFAULT_SESSION_TTL_HOURS


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _parse_iso(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_session(user_id: int, db_path: Optional[str] = None) -> str:
    """为指定用户创建会话并返回裸 session_id 字符串。

    调用方仅负责把返回的字符串写入 Set-Cookie，不得把完整 Cookie 头当 session_id。
    """
    ensure_initialized(db_path)
    session_id = secrets.token_urlsafe(32)
    created = _now()
    expires = created + timedelta(hours=_ttl_hours())
    with write_transaction(db_path) as conn:
        conn.execute(
            "INSERT INTO sessions (session_id, user_id, created_at, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (session_id, int(user_id), _iso(created), _iso(expires)),
        )
    return session_id


def get_session_user(session_id: Optional[str], db_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    """根据裸 session_id 返回会话用户信息；不存在或过期返回 None。"""
    if not session_id:
        return None
    path = ensure_initialized(db_path)
    conn = connect(path)
    try:
        row = conn.execute(
            "SELECT s.session_id, s.user_id, s.expires_at, "
            "u.username, u.role, u.display_name "
            "FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.session_id = ?",
            (session_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    expires = _parse_iso(row["expires_at"])
    if expires is None or expires <= _now():
        delete_session(session_id, db_path)
        return None
    return {
        "session_id": row["session_id"],
        "user_id": int(row["user_id"]),
        "username": row["username"],
        "role": row["role"],
        "display_name": row["display_name"],
    }


def get_session_user_from_header(cookie_header: Optional[str], db_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    """从 Cookie 请求头解析 session_id 并校验会话。"""
    session_id = extract_session_id(cookie_header)
    if not session_id:
        return None
    return get_session_user(session_id, db_path)


def delete_session(session_id: Optional[str], db_path: Optional[str] = None) -> None:
    """删除指定会话；会话不存在时静默返回。"""
    if not session_id:
        return
    ensure_initialized(db_path)
    try:
        with write_transaction(db_path) as conn:
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
    except BusyError:
        raise


def delete_session_by_header(cookie_header: Optional[str], db_path: Optional[str] = None) -> None:
    """从 Cookie 请求头解析并删除会话。"""
    session_id = extract_session_id(cookie_header)
    delete_session(session_id, db_path)


def purge_expired_sessions(db_path: Optional[str] = None) -> int:
    """清理过期会话，返回删除行数。"""
    ensure_initialized(db_path)
    now_text = _iso(_now())
    with write_transaction(db_path) as conn:
        cur = conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_text,))
        return int(cur.rowcount or 0)


def build_session_cookie(session_id: str, max_age: Optional[int] = None) -> str:
    """构造 Set-Cookie 头值，仅供路由层使用。"""
    ttl = max_age if max_age is not None else _ttl_hours() * 3600
    return (
        f"{SESSION_COOKIE_NAME}={session_id}; Path=/; HttpOnly; SameSite=Lax; "
        f"Max-Age={int(ttl)}"
    )


def build_clear_session_cookie() -> str:
    """构造清除会话的 Set-Cookie 头值。"""
    return f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"

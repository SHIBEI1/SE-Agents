"""注册判重、登录凭据校验、角色识别与 /api/me 数据。

本模块只负责账号相关的业务规则与数据读写，不包含 HTTP 拼装逻辑。
- 注册：username 去空白后判重，重复抛 ConflictError；密码只存 PBKDF2 哈希。
- 登录：校验密码，成功返回裸 session_id 字符串（由路由层拼装 Set-Cookie）。
- 会话用户信息与 /api/me 数据：只从 sessions/users 读取，不回显密码哈希。
- 统一校验链的会话/角色部分由 require_session / require_role 提供，
  供各路由模块复用；owner 与业务规则由各自服务层继续校验。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from db import (
    BusyError,
    connection,
    ensure_initialized,
    row_to_dict,
    write_transaction,
)
from security import hash_password, verify_password
from session import create_session, get_session_user
from validation import (
    validate_login_payload,
    validate_register_payload,
)

# ---------------------------------------------------------------------------
# 业务异常
# ---------------------------------------------------------------------------


class AuthError(Exception):
    """账号相关业务错误基类，携带统一错误码。"""

    code: str = "400 BAD_REQUEST"

    def __init__(self, message: str, fields: Optional[dict[str, str]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.fields = fields or {}


class ValidationError(AuthError):
    """字段校验失败，对应 422 VALIDATION_ERROR。"""

    code = "422 VALIDATION_ERROR"


class ConflictError(AuthError):
    """唯一约束冲突，对应 409 CONFLICT。"""

    code = "409 CONFLICT"


class CredentialsError(AuthError):
    """用户名或密码错误，对应 401 UNAUTHENTICATED。"""

    code = "401 UNAUTHENTICATED"


class UnauthenticatedError(AuthError):
    """未登录或会话失效，对应 401 UNAUTHENTICATED。"""

    code = "401 UNAUTHENTICATED"


class ForbiddenError(AuthError):
    """角色或资源权限不足，对应 403 FORBIDDEN。"""

    code = "403 FORBIDDEN"


class NotFoundError(AuthError):
    """资源不存在，对应 404 NOT_FOUND。"""

    code = "404 NOT_FOUND"


# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------


def _user_public(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """构造可返回给前端或服务层的用户公开信息（不含 password_hash）。"""
    data = row_to_dict(row) if isinstance(row, sqlite3.Row) else dict(row)
    return {
        "user_id": int(data["id"]),
        "username": data["username"],
        "role": data["role"],
        "display_name": data["display_name"],
    }


def _find_by_username(username: str, db_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    path = ensure_initialized(db_path)
    with connection(path) as conn:
        row = conn.execute(
            "SELECT id, username, password_hash, role, display_name, created_at "
            "FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    return row_to_dict(row)


def _find_by_id(user_id: int, db_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    path = ensure_initialized(db_path)
    with connection(path) as conn:
        row = conn.execute(
            "SELECT id, username, password_hash, role, display_name, created_at "
            "FROM users WHERE id = ?",
            (int(user_id),),
        ).fetchone()
    return row_to_dict(row)


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------


def register_user(payload: Any, db_path: Optional[str] = None) -> dict[str, Any]:
    """注册账号并返回公开用户信息。

    校验失败抛 ValidationError（带 fields）；用户名已存在抛 ConflictError。
    事务内完成判重与插入，唯一约束由数据库兜底。
    """
    cleaned, fields = validate_register_payload(payload)
    if fields:
        raise ValidationError("提交内容校验未通过，请检查字段提示", fields)

    username = cleaned["username"]
    password = cleaned["password"]
    role = cleaned["role"]
    display_name = cleaned["display_name"]

    password_hash = hash_password(password)
    created_at = _now_iso()

    path = ensure_initialized(db_path)
    try:
        with write_transaction(path) as conn:
            existing = conn.execute(
                "SELECT 1 FROM users WHERE username = ?", (username,)
            ).fetchone()
            if existing is not None:
                raise ConflictError("用户名已存在")
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, role, display_name, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (username, password_hash, role, display_name, created_at),
            )
            new_id = int(cur.lastrowid or 0)
    except sqlite3.IntegrityError as exc:
        raise ConflictError("用户名已存在") from exc
    except AuthError:
        raise
    except BusyError:
        raise

    return {
        "user_id": new_id,
        "username": username,
        "role": role,
        "display_name": display_name,
    }


# ---------------------------------------------------------------------------
# 登录
# ---------------------------------------------------------------------------


def authenticate(username: str, password: str, db_path: Optional[str] = None) -> dict[str, Any]:
    """校验用户名与密码，成功返回公开用户信息，失败抛 CredentialsError。"""
    user = _find_by_username(username, db_path)
    if user is None:
        raise CredentialsError("用户名或密码错误")
    if not verify_password(password, str(user.get("password_hash") or "")):
        raise CredentialsError("用户名或密码错误")
    return _user_public(user)


def login_user(payload: Any, db_path: Optional[str] = None) -> tuple[dict[str, Any], str]:
    """登录并创建会话。

    返回 (public_user, session_id)：session_id 为裸字符串，路由层负责拼装
    Set-Cookie，严禁把完整 Cookie 头当 session_id 使用。
    校验失败抛 ValidationError；凭据错误抛 CredentialsError，且不创建会话。
    """
    cleaned, fields = validate_login_payload(payload)
    if fields:
        raise ValidationError("提交内容校验未通过，请检查字段提示", fields)

    user = authenticate(cleaned["username"], cleaned["password"], db_path)
    session_id = create_session(int(user["user_id"]), db_path)
    return user, session_id


# ---------------------------------------------------------------------------
# 会话与角色校验（统一校验链前半段）
# ---------------------------------------------------------------------------


def require_session(cookie_header: Optional[str], db_path: Optional[str] = None) -> dict[str, Any]:
    """从 Cookie 请求头解析并校验会话，未登录或过期抛 UnauthenticatedError。"""
    user = get_session_user_from_header_safe(cookie_header, db_path)
    if user is None:
        raise UnauthenticatedError("请先登录")
    return user


def get_session_user_from_header_safe(
    cookie_header: Optional[str], db_path: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """封装 session.get_session_user_from_header，统一异常语义。"""
    from session import get_session_user_from_header

    try:
        return get_session_user_from_header(cookie_header, db_path)
    except BusyError:
        raise


def current_user(cookie_header: Optional[str], db_path: Optional[str] = None) -> dict[str, Any]:
    """返回 /api/me 所需数据：{user_id, username, role, display_name}。

    未登录或会话失效抛 UnauthenticatedError。"""
    session_user = get_session_user_from_header_safe(cookie_header, db_path)
    if session_user is None:
        raise UnauthenticatedError("请先登录")
    row = _find_by_id(int(session_user["user_id"]), db_path)
    if row is None:
        raise UnauthenticatedError("请先登录")
    return _user_public(row)


def require_role(user: dict[str, Any], *roles: str) -> None:
    """角色校验：用户角色不在允许集合中时抛 ForbiddenError。"""
    if not roles:
        return
    role = str(user.get("role") or "")
    if role not in roles:
        raise ForbiddenError("当前账号无权执行该操作")


def require_session_role(
    cookie_header: Optional[str], roles: tuple[str, ...] = (), db_path: Optional[str] = None
) -> dict[str, Any]:
    """会话校验 + 角色校验的组合入口。

    校验链：会话校验 → 角色校验；后续 owner 与业务规则由各服务层继续校验。
    未登录抛 UnauthenticatedError（401），角色不符抛 ForbiddenError（403）。
    返回会话用户信息字典（含 user_id/username/role/display_name）。
    """
    session_user = get_session_user_from_header_safe(cookie_header, db_path)
    if session_user is None:
        raise UnauthenticatedError("请先登录")
    if roles:
        if str(session_user.get("role") or "") not in roles:
            raise ForbiddenError("当前账号无权执行该操作")
    return {
        "session_id": session_user.get("session_id"),
        "user_id": int(session_user["user_id"]),
        "username": session_user["username"],
        "role": session_user["role"],
        "display_name": session_user["display_name"],
    }


# ---------------------------------------------------------------------------
# 管理员 / 负责人等角色常量（供路由直接引用，避免散落字面量）
# ---------------------------------------------------------------------------

ROLE_STUDENT = "student"
ROLE_CLUB_LEADER = "club_leader"
ROLE_ADMIN = "admin"

ALL_ROLES: tuple[str, ...] = (ROLE_STUDENT, ROLE_CLUB_LEADER, ROLE_ADMIN)

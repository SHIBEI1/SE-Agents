"""账号与会话服务：注册、登录、退出、会话校验与 /api/me 数据。

职责边界：
- 本模块只做业务逻辑与数据库访问，不构造 HTTP 响应、不拼装 Set-Cookie 头、
  不读取请求头；Cookie 头由路由层使用 security.build_session_cookie 统一拼装。
- 登录/注册成功后返回裸 session_id 字符串（或用户字典），严禁返回完整 Set-Cookie 头。
- 密码只以 security.hash_password 生成的带盐 PBKDF2 哈希写入 users.password_hash。
- 所有 SQL 使用参数化查询；写操作统一走 db.write_transaction()，
  并发控制依赖 SQLite 的 BEGIN IMMEDIATE 与 busy_timeout，不使用 Python 线程锁。
- 唯一约束冲突（用户名已存在）与写锁超时分别映射为 409 /* 503，由调用方按契约返回。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Optional

from db import (
    resolve_session_ttl_hours,
    write_transaction,
    read_connection,
)
from security import (
    generate_session_id,
    hash_password,
    verify_password,
)
from validation import (
    ApiError,
    ERROR_CONFLICT,
    ERROR_UNAUTHENTICATED,
    ERROR_UNAVAILABLE,
    ERROR_VALIDATION,
    require_session,
    validate_login_payload,
    validate_register_payload,
)
from db import ROLES as _ROLES  # noqa: F401  (供类型提示/测试引用，避免重复定义)

# 时间格式：与 validation.parse_iso_datetime 输出一致，便于字典序比较过期时间。
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S"

# 会话有效期小时数唯一来源为 db.resolve_session_ttl_hours()，此处不重复定义常量值。


def _now() -> datetime:
    """返回当前本地时间（秒级），统一写入 created_at / expires_at / registered_at。"""
    return datetime.now().replace(microsecond=0)


def _fmt(ts: datetime) -> str:
    return ts.strftime(_TS_FORMAT)


def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    """将 users 行转换为接口返回的用户字典（不含密码哈希）。"""
    return {
        "user_id": int(row["id"]),
        "username": row["username"],
        "role": row["role"],
        "display_name": row["display_name"],
    }


def _is_busy_error(exc: sqlite3.Error) -> bool:
    """判断是否为 SQLite 写锁等待超时（busy/locked）。"""
    text = str(exc).lower()
    return "locked" in text or "busy" in text


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------
def register_user(body: Any) -> dict[str, Any]:
    """注册本地账号。

    校验链：字段校验（422）→ 用户名去空白后唯一性检查（409）。
    成功后返回 {user_id, username, role, display_name}，不创建会话，
    调用方（路由层）按契约返回 201。
    """
    payload = validate_register_payload(body)
    username = payload["username"]
    password = payload["password"]
    display_name = payload["display_name"]
    role = payload["role"]

    password_hash = hash_password(password)
    created_at = _fmt(_now())

    try:
        with write_transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE username = ?", (username,)
            ).fetchone()
            if existing is not None:
                raise ApiError(409, "用户名已存在", code=ERROR_CONFLICT)
            try:
                cur = conn.execute(
                    "INSERT INTO users (username, password_hash, role, display_name, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (username, password_hash, role, display_name, created_at),
                )
            except sqlite3.IntegrityError as exc:
                # 并发注册同名：数据库唯一约束兜底，整体回滚。
                raise ApiError(409, "用户名已存在", code=ERROR_CONFLICT) from exc
            user_id = int(cur.lastrowid)
    except ApiError:
        raise
    except sqlite3.Error as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise

    return {
        "user_id": user_id,
        "username": username,
        "role": role,
        "display_name": display_name,
    }


# ---------------------------------------------------------------------------
# 登录 / 退出
# ---------------------------------------------------------------------------
def login_user(body: Any) -> dict[str, Any]:
    """校验凭据并创建服务端会话。

    返回 {"session_id": 裸字符串, "user": {user_id, username, role, display_name},
          "max_age_seconds": int, "expires_at": str}。
    session_id 为裸 token；路由层用 security.build_session_cookie(session_id, max_age)
    拼装 Set-Cookie 头，严禁把完整 Cookie 头当 session_id 返回。
    密码错误返回 401，且不创建会话行。
    """
    payload = validate_login_payload(body)
    username = payload["username"]
    password = payload["password"]

    try:
        with write_transaction() as conn:
            row = conn.execute(
                "SELECT id, username, password_hash, role, display_name FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            if row is None or not verify_password(password, row["password_hash"]):
                raise ApiError(401, "用户名或密码错误", code=ERROR_UNAUTHENTICATED)

            ttl_hours = resolve_session_ttl_hours()
            now = _now()
            expires_at = now + timedelta(hours=ttl_hours)
            session_id = generate_session_id()

            # 清理该用户已过期会话，避免残留行；不影响当前新会话。
            conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND expires_at <= ?",
                (int(row["id"]), _fmt(now)),
            )
            try:
                conn.execute(
                    "INSERT INTO sessions (session_id, user_id, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?)",
                    (session_id, int(row["id"]), _fmt(now), _fmt(expires_at)),
                )
            except sqlite3.IntegrityError as exc:
                raise ApiError(401, "登录失败，请重试", code=ERROR_UNAUTHENTICATED) from exc

            user = _row_to_user(row)
    except ApiError:
        raise
    except sqlite3.Error as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise

    return {
        "session_id": session_id,
        "user": user,
        "max_age_seconds": ttl_hours * 3600,
        "expires_at": _fmt(expires_at),
    }


def logout_session(session_id: Optional[str]) -> None:
    """删除会话行。会话不存在时静默成功（幂等），便于路由层统一清除 Cookie。"""
    if not session_id:
        return
    try:
        with write_transaction() as conn:
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
    except sqlite3.Error as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise


# ---------------------------------------------------------------------------
# 会话校验与 /api/me
# ---------------------------------------------------------------------------
def load_session(session_id: str) -> Optional[dict[str, Any]]:
    """按裸 session_id 校验会话；有效返回用户字典，过期/不存在返回 None。

    返回字典包含 user_id、username、role、display_name，供 validation.require_session
    的校验链（load_session 回调）与 require_role / require_owner 直接使用。
    """
    if not isinstance(session_id, str) or not session_id:
        return None
    now_text = _fmt(_now())
    try:
        with read_connection() as conn:
            row = conn.execute(
                "SELECT u.id AS id, u.username AS username, u.role AS role, "
                "u.display_name AS display_name, s.expires_at AS expires_at "
                "FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.session_id = ?",
                (session_id,),
            ).fetchone()
    except sqlite3.Error as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise

    if row is None:
        return None
    if str(row["expires_at"]) <= now_text:
        # 过期会话不再有效；清理交由登录时的惰性删除，这里不写库。
        return None
    return _row_to_user(row)


def require_login(headers: object) -> dict[str, Any]:
    """统一校验链第一步：从请求头 Cookie 提取裸 session_id 并校验会话。

    复用 validation.require_session；失效或缺失抛 401。
    返回用户字典 {user_id, username, role, display_name}。
    """
    _sid, user = require_session(headers, load_session)
    return user
def get_me(headers: object) -> dict[str, Any]:
    """GET /api/me：返回当前登录用户；未登录抛 401。"""
    return require_login(headers)
    return require_login(headers)


# ---------------------------------------------------------------------------
# 防御性辅助：从异常构造统一错误响应所需的 ApiError
# ---------------------------------------------------------------------------
def session_error() -> ApiError:
    """统一构造未登录错误，供页面路由跳转分支复用。"""
    return ApiError(401, "请先登录", code=ERROR_UNAUTHENTICATED)


def role_error() -> ApiError:
    """统一构造角色不符错误。"""
    return ApiError(403, "当前角色无权执行该操作")


def validation_error(fields: dict[str, str], message: str = "参数校验失败") -> ApiError:
    """统一构造 422 字段错误，保留 fields 明细供前端逐条渲染。"""
    return ApiError(422, message, fields=fields, code=ERROR_VALIDATION)

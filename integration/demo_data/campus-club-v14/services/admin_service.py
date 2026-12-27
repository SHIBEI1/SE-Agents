"""管理员只读汇总服务：活动报名人数汇总、活动详情与报名学生摘要。

职责边界：
- 所有函数只读，不写库；依赖 db.read_connection() 提供的只读连接上下文。
- 统一校验链：会话校验（require_login）→ 角色校验（admin）。
- 汇总列表基于只读视图 activity_read_summary；详情查询活动自身字段与报名学生摘要。

返回结构（供 routes/admin_routes.py 直接放入 ok_payload）：
- list_activity_summaries(headers) -> list[dict]
    [{id, title, owner_username, status, starts_at, registration_count}]
- get_activity_detail(headers, activity_id) -> dict
    {activity: {id, title, location, description, status, starts_at,
                created_at, updated_at, published_at, owner_id,
                owner_username, owner_display_name},
     registration_count: int,
     registrations: [{student_id, username, display_name, registered_at}]}

错误：
- 未登录：ApiError(401)
- 非管理员：ApiError(403)
- 活动不存在：ApiError(404)
- SQLite 锁等待/不可用：ApiError(503)
"""

from __future__ import annotations

import sqlite3
from typing import Any, Optional

from db import read_connection  # 只读上下文：不开启写事务，结束时显式关闭连接
from validation import (
    ApiError,
    ERROR_NOT_FOUND,
    ERROR_UNAVAILABLE,
    require_business_rule,
    require_role,
)
from services.auth_service import require_login

# 角色常量仅用于本模块的角色校验；取值与 db.ROLES 一致。
_ADMIN_ROLE = "admin"

# 锁等待/不可用判定：SQLite 报 busytimeout 或 locked 时统一转 503。
_BUSY_SUBSTRINGS = ("database is locked", "database table is locked", "busy")

_SUMMARY_SQL = """
    SELECT
        id,
        title,
        owner_username,
        status,
        starts_at,
        registration_count
    FROM activity_read_summary
    ORDER BY id DESC
"""

_DETAIL_ACTIVITY_SQL = """
    SELECT
        a.id AS id,
        a.title AS title,
        a.location AS location,
        a.description AS description,
        a.status AS status,
        a.starts_at AS starts_at,
        a.created_at AS created_at,
        a.updated_at AS updated_at,
        a.published_at AS published_at,
        a.owner_id AS owner_id,
        u.username AS owner_username,
        u.display_name AS owner_display_name
    FROM activities a
    JOIN users u ON u.id = a.owner_id
    WHERE a.id = ?
"""

_DETAIL_REGISTRATION_COUNT_SQL = """
    SELECT COUNT(*) AS cnt FROM registrations WHERE activity_id = ?
"""

_DETAIL_REGISTRATIONS_SQL = """
    SELECT
        r.student_id AS student_id,
        u.username AS username,
        u.display_name AS display_name,
        r.registered_at AS registered_at
    FROM registrations r
    JOIN users u ON u.id = r.student_id
    WHERE r.activity_id = ?
    ORDER BY r.registered_at ASC, r.id ASC
"""


def _is_busy_error(exc: BaseException) -> bool:
    """判断异常是否源于 SQLite 锁等待或数据库不可用。"""
    if not isinstance(exc, sqlite3.Error):
        return False
    text = str(exc).lower()
    return any(key in text for key in _BUSY_SUBSTRINGS)


def _coerce_int(value: Any) -> Optional[int]:
    """将路径参数规整为正整数；非法值返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            number = int(text)
            return number if number > 0 else None
    return None


def _row_to_summary(row: sqlite3.Row) -> dict[str, Any]:
    """将汇总视图行转换为响应字典。"""
    count = row["registration_count"]
    try:
        count_int = int(count) if count is not None else 0
    except (TypeError, ValueError):
        count_int = 0
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "owner_username": row["owner_username"],
        "status": row["status"],
        "starts_at": row["starts_at"],
        "registration_count": count_int,
    }


def _row_to_activity_detail(row: sqlite3.Row) -> dict[str, Any]:
    """将活动详情行转换为响应字典。"""
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "location": row["location"],
        "description": row["description"],
        "status": row["status"],
        "starts_at": row["starts_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "published_at": row["published_at"],
        "owner_id": int(row["owner_id"]),
        "owner_username": row["owner_username"],
        "owner_display_name": row["owner_display_name"],
    }


def _row_to_registration(row: sqlite3.Row) -> dict[str, Any]:
    """将报名学生摘要行转换为响应字典。"""
    return {
        "student_id": int(row["student_id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "registered_at": row["registered_at"],
    }


def _require_admin(headers: object) -> dict[str, Any]:
    """校验链：会话校验 → 管理员角色校验；返回当前用户字典。"""
    user = require_login(headers)
    require_role(user, (_ADMIN_ROLE,))
    return user


def list_activity_summaries(headers: object) -> list[dict[str, Any]]:
    """管理员只读查询全部活动与报名人数汇总（基于只读视图）。"""
    _require_admin(headers)
    try:
        with read_connection() as conn:
            rows = conn.execute(_SUMMARY_SQL).fetchall()
    except sqlite3.Error as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "数据库繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise
    return [_row_to_summary(row) for row in rows]


def get_activity_detail(headers: object, activity_id: Any) -> dict[str, Any]:
    """管理员只读查询单个活动详情、报名人数与报名学生摘要。

    活动不存在返回 404；非管理员 403；未登录 401。
    """
    _require_admin(headers)

    parsed_id = _coerce_int(activity_id)
    require_business_rule(parsed_id is not None, 404, "活动不存在")
    assert parsed_id is not None  # 便于类型收窄

    try:
        with read_connection() as conn:
            activity_row = conn.execute(_DETAIL_ACTIVITY_SQL, (parsed_id,)).fetchone()
            if activity_row is None:
                raise ApiError(404, "活动不存在", code=ERROR_NOT_FOUND)
            count_row = conn.execute(
                _DETAIL_REGISTRATION_COUNT_SQL, (parsed_id,)
            ).fetchone()
            registration_rows = conn.execute(
                _DETAIL_REGISTRATIONS_SQL, (parsed_id,)
            ).fetchall()
    except sqlite3.Error as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "数据库繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise

    count_value = count_row["cnt"] if count_row is not None else 0
    try:
        registration_count = int(count_value) if count_value is not None else 0
    except (TypeError, ValueError):
        registration_count = 0

    return {
        "activity": _row_to_activity_detail(activity_row),
        "registration_count": registration_count,
        "registrations": [_row_to_registration(row) for row in registration_rows],
    }

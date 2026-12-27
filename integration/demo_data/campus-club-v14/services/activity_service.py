"""活动管理服务：负责人创建草稿、编辑本人活动、发布、本人活动列表。

职责：
- create_activity(headers, body)：校验会话→角色(club_leader)→字段(422)，插入草稿。
- update_activity(headers, activity_id, body)：校验会话→角色→字段→存在性(404)→owner(403)，覆盖更新。
- publish_activity(headers, activity_id)：校验会话→角色→存在性(404)→owner(403)，写入 status=published 与 published_at。
- list_my_activities(headers)：返回当前负责人创建的全部活动（含草稿与已发布）。

设计约束：
- 统一返回 dict 数据对象，路由层负责组装 (status, headers, body)。
- 所有写操作在单个 write_transaction 内完成校验与写入，失败整体回滚。
- 不使用 Python 线程锁跨事务；并发依赖 BEGIN IMMEDIATE 与 busy_timeout。
- 非 owner 与角色不符返回 403；活动不存在返回 404；字段错误返回 422 附 fields。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Optional

from db import read_connection, write_transaction
from services.auth_service import load_session
from validation import (
    ApiError,
    ERROR_CONFLICT,
    ERROR_NOT_FOUND,
    ERROR_UNAVAILABLE,
    as_text,
    require_owner,
    require_role,
    require_session,
    validate_activity_payload,
)

# 时间文本格式：与 validation.parse_iso_datetime 的输出保持一致。
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S"
_LEADER_ROLE = "club_leader"
_DRAFT_STATUS = "draft"
_PUBLISHED_STATUS = "published"


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _fmt(dt: datetime) -> str:
    return dt.strftime(_TS_FORMAT)


def _is_busy_error(exc: BaseException) -> bool:
    """判断是否为 SQLite 写锁等待超时类错误。"""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _row_to_activity(row: sqlite3.Row) -> dict[str, Any]:
    """把数据库行映射为接口返回的活动字典。"""
    return {
        "id": row["id"],
        "owner_id": row["owner_id"],
        "title": row["title"],
        "starts_at": row["starts_at"],
        "location": row["location"],
        "description": row["description"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "published_at": row["published_at"],
    }


def _fetch_activity(conn: sqlite3.Connection, activity_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT id, owner_id, title, starts_at, location, description, "
        "status, created_at, updated_at, published_at "
        "FROM activities WHERE id = ?",
        (activity_id,),
    ).fetchone()


def _load_leader(headers: object) -> dict[str, Any]:
    """校验链第 1、2 步：会话校验 + 负责人角色校验。"""
    _, user = require_session(headers, load_session)
    require_role(user, (_LEADER_ROLE,))
    return user


def create_activity(headers: object, body: Any) -> dict[str, Any]:
    """创建草稿活动，返回包含 id 的活动字典。"""
    user = _load_leader(headers)
    fields = validate_activity_payload(body)
    now_text = _fmt(_now())
    try:
        with write_transaction() as conn:
            cur = conn.execute(
                "INSERT INTO activities "
                "(owner_id, title, starts_at, location, description, status, "
                "created_at, updated_at, published_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                (
                    int(user["user_id"]),
                    fields["title"],
                    fields["starts_at"],
                    fields["location"],
                    fields["description"],
                    _DRAFT_STATUS,
                    now_text,
                    now_text,
                ),
            )
            new_id = int(cur.lastrowid)
            row = _fetch_activity(conn, new_id)
    except ApiError:
        raise
    except sqlite3.OperationalError as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise
    if row is None:  # 理论上不会发生，防御性处理。
        raise ApiError(500, "活动创建后无法读取")
    return _row_to_activity(row)


def update_activity(headers: object, activity_id: int, body: Any) -> dict[str, Any]:
    """编辑本人活动；非 owner 返回 403，活动不存在返回 404。"""
    user = _load_leader(headers)
    fields = validate_activity_payload(body)
    now_text = _fmt(_now())
    try:
        with write_transaction() as conn:
            row = _fetch_activity(conn, activity_id)
            if row is None:
                raise ApiError(404, "活动不存在", code=ERROR_NOT_FOUND)
            require_owner(user, row["owner_id"])
            conn.execute(
                "UPDATE activities SET title = ?, starts_at = ?, location = ?, "
                "description = ?, updated_at = ? WHERE id = ?",
                (
                    fields["title"],
                    fields["starts_at"],
                    fields["location"],
                    fields["description"],
                    now_text,
                    activity_id,
                ),
            )
            updated = _fetch_activity(conn, activity_id)
    except ApiError:
        raise
    except sqlite3.OperationalError as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise
    if updated is None:
        raise ApiError(404, "活动不存在", code=ERROR_NOT_FOUND)
    return _row_to_activity(updated)


def publish_activity(headers: object, activity_id: int) -> dict[str, Any]:
    """发布本人活动：写入 status=published 与 published_at。

    已发布活动再次发布保持幂等：不覆盖首次 published_at。
    """
    user = _load_leader(headers)
    now_text = _fmt(_now())
    try:
        with write_transaction() as conn:
            row = _fetch_activity(conn, activity_id)
            if row is None:
                raise ApiError(404, "活动不存在", code=ERROR_NOT_FOUND)
            require_owner(user, row["owner_id"])
            if row["status"] != _PUBLISHED_STATUS:
                conn.execute(
                    "UPDATE activities SET status = ?, published_at = ?, updated_at = ? "
                    "WHERE id = ?",
                    (_PUBLISHED_STATUS, now_text, now_text, activity_id),
                )
            published = _fetch_activity(conn, activity_id)
    except ApiError:
        raise
    except sqlite3.OperationalError as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise
    if published is None:
        raise ApiError(404, "活动不存在", code=ERROR_NOT_FOUND)
    return _row_to_activity(published)


def list_my_activities(headers: object) -> list[dict[str, Any]]:
    """返回当前负责人创建的全部活动（含草稿与已发布），按创建时间倒序。"""
    user = _load_leader(headers)
    try:
        with read_connection() as conn:
            rows = conn.execute(
                "SELECT id, owner_id, title, starts_at, location, description, "
                "status, created_at, updated_at, published_at "
                "FROM activities WHERE owner_id = ? "
                "ORDER BY created_at DESC, id DESC",
                (int(user["user_id"]),),
            ).fetchall()
    except sqlite3.OperationalError as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise
    return [_row_to_activity(row) for row in rows]


def get_activity_for_owner(headers: object, activity_id: int) -> dict[str, Any]:
    """读取本人活动详情，供负责人编辑页预填表单。"""
    user = _load_leader(headers)
    try:
        with read_connection() as conn:
            row = _fetch_activity(conn, activity_id)
    except sqlite3.OperationalError as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise
    if row is None:
        raise ApiError(404, "活动不存在", code=ERROR_NOT_FOUND)
    require_owner(user, row["owner_id"])
    return _row_to_activity(row)


def _coerce_int(value: Any) -> Optional[int]:
    """把路由传入的路径参数规整为整数；非法返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = as_text(value)
    if not text.isdigit():
        return None
    return int(text)


# 显式声明常用写入冲突错误码来源，避免本模块定义重复常量。
_ = ERROR_CONFLICT

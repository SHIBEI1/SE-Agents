"""学生已发布活动列表、报名与我的报名服务。

职责：
- list_published_activities(headers)：学生可读的已发布活动列表。
- register_activity(headers, activity_id)：学生报名，数据库 UNIQUE(activity_id, student_id)
  兜底拒绝重复报名（409）；活动不存在 404；未发布 422；锁冲突 503 且事务回滚。
- list_my_registrations(headers)：当前学生报名记录。

模块间依赖只使用 db.py / validation.py / security.py / services.auth_service 的公开函数。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Optional

from db import write_transaction, read_connection
from validation import (
    ApiError,
    ERROR_CONFLICT,
    ERROR_NOT_FOUND,
    ERROR_UNAVAILABLE,
    ERROR_VALIDATION,
    require_role,
    require_session,
)
from services.auth_service import load_session

_TS_FORMAT = "%Y-%m-%dT%H:%M:%S"
_STUDENT_ROLE = "student"
_REGISTERED_STATUS = "registered"
_PUBLISHED_STATUS = "published"


def _now() -> datetime:
    return datetime.now()


def _fmt(ts: datetime) -> str:
    return ts.strftime(_TS_FORMAT)


def _is_busy_error(exc: sqlite3.Error) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def _coerce_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
    return None


def _require_student(headers: Any) -> dict[str, Any]:
    """校验链第 1、2 步：会话校验 + 学生角色校验。"""
    _session_id, user = require_session(headers, load_session)
    require_role(user, (_STUDENT_ROLE,))
    return user


def _row_to_published_activity(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "starts_at": row["starts_at"],
        "location": row["location"],
        "description": row["description"],
    }


def list_published_activities(headers: Any) -> list[dict[str, Any]]:
    """返回全部已发布活动（按开始时间升序）。"""
    # 会话校验（任意已登录角色可读）
    require_session(headers, load_session)
    with read_connection() as conn:
        rows = conn.execute(
            """SELECT id, title, starts_at, location, description
               FROM activities
               WHERE status = ?
               ORDER BY starts_at ASC, id ASC""",
            (_PUBLISHED_STATUS,),
        ).fetchall()
    return [_row_to_published_activity(row) for row in rows]


def register_activity(headers: Any, activity_id: Any) -> dict[str, Any]:
    """学生报名已发布活动。

    事务内完成：学生校验 → 活动存在/已发布校验 → 插入报名。
    唯一约束冲突回滚并抛 409；锁等待超时回滚并抛 503。
    """
    user = _require_student(headers)
    student_id = _coerce_int(user.get("user_id"))
    if student_id is None:
        raise ApiError(401, "会话信息无效，请重新登录")

    target_id = _coerce_int(activity_id)
    if target_id is None:
        raise ApiError(422, "活动标识不合法", fields={"activity_id": "活动标识必须为正整数"})

    try:
        with write_transaction() as conn:
            row = conn.execute(
                "SELECT id, status FROM activities WHERE id = ?",
                (target_id,),
            ).fetchone()
            if row is None:
                raise ApiError(404, "活动不存在")
            if row["status"] != _PUBLISHED_STATUS:
                raise ApiError(
                    422,
                    "活动尚未发布，无法报名",
                    fields={"activity_id": "活动尚未发布"},
                )

            registered_at = _fmt(_now())
            try:
                conn.execute(
                    """INSERT INTO registrations (activity_id, student_id, status, registered_at)
                       VALUES (?, ?, ?, ?)""",
                    (target_id, student_id, _REGISTERED_STATUS, registered_at),
                )
            except sqlite3.IntegrityError:
                raise ApiError(
                    409,
                    "已报名该活动",
                    code=ERROR_CONFLICT,
                ) from None
            return {
                "activity_id": target_id,
                "student_id": student_id,
                "status": _REGISTERED_STATUS,
                "registered_at": registered_at,
            }
    except ApiError:
        raise
    except sqlite3.IntegrityError as exc:
        # 外键/唯一约束兜底（例如并发的 INSERT 抢先提交）
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise ApiError(409, "已报名该活动", code=ERROR_CONFLICT) from exc
    except sqlite3.Error as exc:
        if _is_busy_error(exc):
            raise ApiError(503, "系统繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc
        raise


def list_my_registrations(headers: Any) -> list[dict[str, Any]]:
    """返回当前学生的报名记录（活动名称与状态）。"""
    user = _require_student(headers)
    student_id = _coerce_int(user.get("user_id"))
    if student_id is None:
        raise ApiError(401, "会话信息无效，请重新登录")

    with read_connection() as conn:
        rows = conn.execute(
            """SELECT r.activity_id AS activity_id,
                      a.title AS title,
                      r.status AS status,
                      r.registered_at AS registered_at
               FROM registrations r
               JOIN activities a ON a.id = r.activity_id
               WHERE r.student_id = ?
               ORDER BY r.registered_at DESC, r.id DESC""",
            (student_id,),
        ).fetchall()
    return [
        {
            "activity_id": row["activity_id"],
            "title": row["title"],
            "status": row["status"],
            "registered_at": row["registered_at"],
        }
        for row in rows
    ]


# 供路由层直接引用的错误码常量，避免散落字面量。
ERROR_NOT_FOUND = ERROR_NOT_FOUND
ERROR_VALIDATION = ERROR_VALIDATION

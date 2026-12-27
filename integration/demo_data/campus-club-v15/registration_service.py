"""学生活动浏览、报名唯一约束冲突与锁超时回滚处理、我的报名。

本模块只包含业务服务逻辑，不直接处理 HTTP。
- 已发布活动列表：仅返回 status='published' 的活动。
- 学生报名：角色必须为 student；活动必须存在且已发布；
  依赖 UNIQUE(activity_id, student_id) 兜底拒绝重复报名，返回 409。
- 锁冲突由 db.write_transaction 重试，耗尽后抛出 db.BusyError，路由层转 503 BUSY。
- 我的报名：返回当前学生的报名记录及对应活动信息。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Optional

import db
from auth_service import require_role


# ---------------------------------------------------------------------------
# 错误类型
# ---------------------------------------------------------------------------


class RegistrationError(Exception):
    """报名服务基础错误。"""

    code: str = "400 BAD_REQUEST"

    def __init__(self, message: str, fields: Optional[dict[str, str]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.fields = fields or {}


class ForbiddenError(RegistrationError):
    code = "403 FORBIDDEN"


class NotFoundError(RegistrationError):
    code = "404 NOT_FOUND"


class ConflictError(RegistrationError):
    code = "409 CONFLICT"


class ValidationError(RegistrationError):
    code = "422 VALIDATION_ERROR"

ROLE_STUDENT = "student"


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    """返回当前时间的 ISO-8601 文本（秒精度）。"""
    from datetime import datetime

    return datetime.now().replace(microsecond=0).isoformat()



def _require_student(user: dict[str, Any]) -> None:
    """校验当前用户为学生角色，否则抛出 ForbiddenError。"""
    try:
        require_role(user, ROLE_STUDENT)
    except Exception as exc:  # auth_service.ForbiddenError
        raise ForbiddenError("仅学生可以执行该操作") from exc



def _activity_public(row: sqlite3.Row) -> dict[str, Any]:
    """活动公开字段（学生视角）。"""
    return {
        "id": row["id"],
        "title": row["title"],
        "starts_at": row["starts_at"],
        "location": row["location"],
        "description": row["description"],
        "status": row["status"],
    }



def _fetch_activity(conn: sqlite3.Connection, activity_id: int) -> Optional[sqlite3.Row]:
    cur = conn.execute(
        "SELECT id, owner_id, title, starts_at, location, description, status, "
        "created_at, updated_at, published_at FROM activities WHERE id = ?",
        (activity_id,),
    )
    return cur.fetchone()


# ---------------------------------------------------------------------------
# 学生：已发布活动列表
# ---------------------------------------------------------------------------


def list_published_activities(user: dict[str, Any], db_path: Optional[str] = None) -> list[dict[str, Any]]:
    """返回全部已发布活动。任意已登录角色可读，按开始时间升序。"""
    if not user:
        raise ForbiddenError("未登录")
    rows = db.query_all(
        "SELECT id, owner_id, title, starts_at, location, description, status, "
        "created_at, updated_at, published_at FROM activities "
        "WHERE status = 'published' ORDER BY starts_at ASC, id ASC",
        db_path=db_path,
    )
    return [_activity_public(r) for r in rows]


# ---------------------------------------------------------------------------
# 学生：我的报名
# ---------------------------------------------------------------------------


def list_my_registrations(user: dict[str, Any], db_path: Optional[str] = None) -> list[dict[str, Any]]:
    """返回当前学生的报名记录及其活动信息。"""
    _require_student(user)
    rows = db.query_all(
        "SELECT r.id AS registration_id, r.activity_id, r.status, r.registered_at, "
        "a.title, a.starts_at, a.location, a.description "
        "FROM registrations r JOIN activities a ON a.id = r.activity_id "
        "WHERE r.student_id = ? ORDER BY r.registered_at DESC, r.id DESC",
        (user["user_id"],),
        db_path=db_path,
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "registration_id": row["registration_id"],
                "activity_id": row["activity_id"],
                "status": row["status"],
                "registered_at": row["registered_at"],
                "title": row["title"],
                "starts_at": row["starts_at"],
                "location": row["location"],
                "description": row["description"],
            }
        )
    return items


# ---------------------------------------------------------------------------
# 学生：报名
# ---------------------------------------------------------------------------


def register_activity(user: dict[str, Any], activity_id: int, db_path: Optional[str] = None) -> dict[str, Any]:
    """学生报名已发布活动。

    校验链：角色(student) → 活动存在 → 活动已发布 → UNIQUE 约束落库。
    重复报名依赖数据库唯一约束兜底，返回 ConflictError(409)。
    锁冲突重试耗尽由 db.write_transaction 抛出 db.BusyError。
    """
    _require_student(user)
    if not isinstance(activity_id, int) or activity_id <= 0:
        raise ValidationError("活动标识无效", {"activity_id": "活动标识无效"})

    student_id = user["user_id"]

    with db.write_transaction(db_path) as conn:
        activity = _fetch_activity(conn, activity_id)
        if activity is None:
            raise NotFoundError("活动不存在")
        if activity["status"] != "published":
            raise ValidationError("活动尚未发布，无法报名", {"activity_id": "活动尚未发布"})

        registered_at = _now_iso()
        try:
            cur = conn.execute(
                "INSERT INTO registrations (activity_id, student_id, status, registered_at) "
                "VALUES (?, ?, 'registered', ?)",
                (activity_id, student_id, registered_at),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError("已报名该活动") from exc

        return {
            "activity_id": activity_id,
            "student_id": student_id,
            "status": "registered",
            "registered_at": registered_at,
            "registration_id": int(cur.lastrowid or 0),
        }

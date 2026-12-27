"""活动服务：负责人创建草稿、owner 校验编辑、发布与本人活动列表。

本模块只处理活动业务规则，不直接处理 HTTP 请求。所有权限校验前置于写操作，
由调用方（路由层）传入已通过会话校验的当前用户。

接口约定：
- list_my_activities(user, db_path) -> list[dict[str, Any]]
- create_activity(user, payload, db_path) -> dict[str, Any]
- update_activity(user, activity_id, payload, db_path) -> dict[str, Any]
- publish_activity(user, activity_id, db_path) -> dict[str, Any]
- get_activity_for_owner(user, activity_id, db_path) -> dict[str, Any]

错误语义：
- 调用方负责会话校验（未登录 401）；本模块假设 user 已存在。
- 角色不符或非 owner 抛出 ForbiddenError（403）。
- 活动不存在抛出 NotFoundError（404）。
- 字段校验失败抛出 ValidationError（422，附 fields）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

import db
import validation

# ---------------------------------------------------------------------------
# 异常类型
# ---------------------------------------------------------------------------


class ActivityError(Exception):
    """活动业务异常基类。"""

    def __init__(self, message: str, fields: Optional[dict[str, str]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.fields = fields or {}


class ForbiddenError(ActivityError):
    """角色不符或非资源 owner。"""

    def __init__(self, message: str = "无权访问该活动") -> None:
        super().__init__(message)


class NotFoundError(ActivityError):
    """活动不存在。"""

    def __init__(self, message: str = "活动不存在") -> None:
        super().__init__(message)


class ValidationError(ActivityError):
    """字段校验失败，携带逐字段中文错误。"""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__(validation.first_error_message(fields), fields)


# ---------------------------------------------------------------------------
# 常量与工具
# ---------------------------------------------------------------------------

ROLE_CLUB_LEADER = "club_leader"


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _require_club_leader(user: dict[str, Any]) -> None:
    if user.get("role") != ROLE_CLUB_LEADER:
        raise ForbiddenError("仅社团负责人可管理活动")


def _activity_public(row: db.sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """把活动行转换为对外公开的 dict 结构。"""
    data = db.row_to_dict(row) if isinstance(row, db.sqlite3.Row) else dict(row)
    return {
        "id": data["id"],
        "owner_id": data["owner_id"],
        "title": data["title"],
        "starts_at": data["starts_at"],
        "location": data["location"],
        "description": data["description"],
        "status": data["status"],
        "created_at": data["created_at"],
        "updated_at": data["updated_at"],
        "published_at": data.get("published_at"),
    }


def _fetch_activity(conn: db.sqlite3.Connection, activity_id: int) -> Optional[db.sqlite3.Row]:
    cur = conn.execute("SELECT * FROM activities WHERE id = ?", (activity_id,))
    return cur.fetchone()


def _require_owned_activity(
    conn: db.sqlite3.Connection, user: dict[str, Any], activity_id: int
) -> db.sqlite3.Row:
    """校验活动存在且归属当前负责人，返回活动行。"""
    row = _fetch_activity(conn, activity_id)
    if row is None:
        raise NotFoundError("活动不存在")
    if row["owner_id"] != user["user_id"]:
        raise ForbiddenError("无权操作该活动")
    return row


# ---------------------------------------------------------------------------
# 对外服务函数
# ---------------------------------------------------------------------------


def list_my_activities(user: dict[str, Any], db_path: Optional[str] = None) -> list[dict[str, Any]]:
    """返回当前负责人创建的全部活动（草稿与已发布），按更新时间倒序。"""
    _require_club_leader(user)
    rows = db.query_all(
        """
        SELECT * FROM activities
        WHERE owner_id = ?
        ORDER BY updated_at DESC, id DESC
        """,
        (user["user_id"],),
        db_path,
    )
    return [_activity_public(r) for r in rows]


def get_activity_for_owner(
    user: dict[str, Any], activity_id: int, db_path: Optional[str] = None
) -> dict[str, Any]:
    """返回单个活动详情，校验角色与 owner。"""
    _require_club_leader(user)
    with db.connection(db_path) as conn:
        row = _require_owned_activity(conn, user, activity_id)
        return _activity_public(row)


def create_activity(
    user: dict[str, Any], payload: Any, db_path: Optional[str] = None
) -> dict[str, Any]:
    """负责人创建草稿活动。字段校验失败抛出 ValidationError。"""
    _require_club_leader(user)
    cleaned, fields = validation.validate_activity_payload(payload)
    if validation.has_errors(fields):
        raise ValidationError(fields)

    now = _now_iso()
    with db.write_transaction(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO activities
                (owner_id, title, starts_at, location, description, status,
                 created_at, updated_at, published_at)
            VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, NULL)
            """,
            (
                user["user_id"],
                cleaned["title"],
                cleaned["starts_at"],
                cleaned["location"],
                cleaned["description"],
                now,
                now,
            ),
        )
        new_id = int(cur.lastrowid or 0)
        row = _fetch_activity(conn, new_id)
        if row is None:  # pragma: no cover - 理论上不可能
            raise ActivityError("创建活动失败")
        return _activity_public(row)


def update_activity(
    user: dict[str, Any],
    activity_id: int,
    payload: Any,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """负责人编辑本人活动，直接覆盖当前字段并刷新 updated_at。"""
    _require_club_leader(user)
    cleaned, fields = validation.validate_activity_payload(payload)
    if validation.has_errors(fields):
        raise ValidationError(fields)

    now = _now_iso()
    with db.write_transaction(db_path) as conn:
        _require_owned_activity(conn, user, activity_id)
        conn.execute(
            """
            UPDATE activities
               SET title = ?, starts_at = ?, location = ?, description = ?, updated_at = ?
             WHERE id = ? AND owner_id = ?
            """,
            (
                cleaned["title"],
                cleaned["starts_at"],
                cleaned["location"],
                cleaned["description"],
                now,
                activity_id,
                user["user_id"],
            ),
        )
        row = _fetch_activity(conn, activity_id)
        if row is None:  # pragma: no cover - 已校验存在
            raise NotFoundError("活动不存在")
        return _activity_public(row)


def publish_activity(
    user: dict[str, Any], activity_id: int, db_path: Optional[str] = None
) -> dict[str, Any]:
    """负责人发布本人活动。

    发布幂等：若已为 published，保留原 published_at，不重复改写。
    """
    _require_club_leader(user)
    now = _now_iso()
    with db.write_transaction(db_path) as conn:
        row = _require_owned_activity(conn, user, activity_id)
        if row["status"] == "published":
            return _activity_public(row)
        conn.execute(
            """
            UPDATE activities
               SET status = 'published', published_at = ?, updated_at = ?
             WHERE id = ? AND owner_id = ?
            """,
            (now, now, activity_id, user["user_id"]),
        )
        updated = _fetch_activity(conn, activity_id)
        if updated is None:  # pragma: no cover
            raise NotFoundError("活动不存在")
        return _activity_public(updated)

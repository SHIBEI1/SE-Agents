"""负责人报名名单查询服务。

职责：
- 校验调用者为 club_leader 且为活动 owner（owner 隔离）。
- 查询本人活动的报名名单；支持按学生账号或姓名关键词筛选。
- 名单为空或筛选无结果时返回空列表，由页面展示空态说明。
- 只读操作，不开启写事务，不写库。

权限校验链：会话已由路由层解析为 user → 本模块校验角色（club_leader）→ 活动 owner → 活动存在性。
"""

from __future__ import annotations

from typing import Any, Optional

import db

ROLE_CLUB_LEADER = "club_leader"


class RosterError(Exception):
    """名单服务基类异常。"""


class ForbiddenError(RosterError):
    """调用者不是 club_leader 或不是该活动 owner。"""


class NotFoundError(RosterError):
    """活动不存在。"""


class ValidationError(RosterError):
    """请求参数不合法（如活动标识格式错误）。"""

    def __init__(self, message: str, fields: Optional[dict[str, str]] = None) -> None:
        super().__init__(message)
        self.fields = fields or {}


def _require_club_leader(user: dict[str, Any]) -> None:
    if not user or user.get("role") != ROLE_CLUB_LEADER:
        raise ForbiddenError("仅社团负责人可查看报名名单")


def _parse_activity_id(activity_id: Any) -> int:
    """严格校验活动标识为数字。"""
    if isinstance(activity_id, int) and not isinstance(activity_id, bool):
        if activity_id > 0:
            return activity_id
        raise ValidationError("活动标识不合法", {"activity_id": "活动标识必须为正整数"})
    text = str(activity_id).strip() if activity_id is not None else ""
    if not text.isdigit():
        raise ValidationError("活动标识不合法", {"activity_id": "活动标识必须为数字"})
    value = int(text)
    if value <= 0:
        raise ValidationError("活动标识不合法", {"activity_id": "活动标识必须为正整数"})
    return value


def _normalize_query(q: Optional[str]) -> str:
    if q is None:
        return ""
    return str(q).strip()


def _fetch_activity(conn: "db.sqlite3.Connection", activity_id: int) -> Optional["db.sqlite3.Row"]:
    cur = conn.execute(
        "SELECT id, owner_id, title, starts_at, location, description, status "
        "FROM activities WHERE id = ?",
        (activity_id,),
    )
    return cur.fetchone()


def _require_owned_activity(conn: "db.sqlite3.Connection", user: dict[str, Any], activity_id: int) -> "db.sqlite3.Row":
    row = _fetch_activity(conn, activity_id)
    if row is None:
        raise NotFoundError("活动不存在")
    if int(row["owner_id"]) != int(user["user_id"]):
        raise ForbiddenError("无权访问该活动名单")
    return row


def get_roster(
    user: dict[str, Any],
    activity_id: Any,
    q: Optional[str] = None,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """返回活动报名名单。

    返回结构：
    {
        "activity": {"id": int, "title": str},
        "total": int,
        "items": [{"student_id": int, "username": str, "display_name": str, "registered_at": str}, ...]
    }

    参数 q 为可选关键词，按学生账号或姓名做大小写不敏感的子串筛选。
    活动无报名或筛选无结果时 items 为空、total 为 0。
    """
    _require_club_leader(user)
    aid = _parse_activity_id(activity_id)
    keyword = _normalize_query(q)

    path = db.ensure_initialized(db_path)
    conn = db.connect(path)
    try:
        activity = _require_owned_activity(conn, user, aid)

        rows = conn.execute(
            """
            SELECT r.student_id AS student_id,
                   u.username AS username,
                   u.display_name AS display_name,
                   r.registered_at AS registered_at
            FROM registrations r
            JOIN users u ON u.id = r.student_id
            WHERE r.activity_id = ?
            ORDER BY r.registered_at ASC, r.id ASC
            """,
            (aid,),
        ).fetchall()
    finally:
        conn.close()

    items: list[dict[str, Any]] = []
    lowered = keyword.lower()
    for row in rows:
        username = row["username"] or ""
        display_name = row["display_name"] or ""
        if lowered and lowered not in username.lower() and lowered not in display_name.lower():
            continue
        items.append(
            {
                "student_id": int(row["student_id"]),
                "username": username,
                "display_name": display_name,
                "registered_at": row["registered_at"],
            }
        )

    return {
        "activity": {"id": int(activity["id"]), "title": activity["title"]},
        "total": len(items),
        "items": items,
    }


def list_roster_items(
    user: dict[str, Any],
    activity_id: Any,
    q: Optional[str] = None,
    db_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    """便捷方法：仅返回名单条目列表。"""
    return get_roster(user, activity_id, q, db_path)["items"]


def get_activity_for_roster(
    user: dict[str, Any],
    activity_id: Any,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """获取活动摘要（供名单页与打印页展示活动名称）。

    仍执行角色与 owner 校验。
    """
    _require_club_leader(user)
    aid = _parse_activity_id(activity_id)
    path = db.ensure_initialized(db_path)
    conn = db.connect(path)
    try:
        activity = _require_owned_activity(conn, user, aid)
    finally:
        conn.close()
    return {
        "id": int(activity["id"]),
        "title": activity["title"],
        "starts_at": activity["starts_at"],
        "location": activity["location"],
        "status": activity["status"],
    }

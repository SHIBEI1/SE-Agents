"""管理员只读汇总服务：基于 activity_read_summary 视图查询全部活动与报名人数。

本模块仅提供只读查询，不包含任何写入路径。
- 角色校验由 auth_service.require_session_role 完成（会话→角色）。
- 活动详情在汇总信息外补充报名学生摘要（只读查询 registrations + users）。
- 所有 SQL 均参数化；查询不开启写事务。
- 错误类型与其它 service 模块保持一致，由 routes_admin 转换为统一 JSON 响应。
"""

from __future__ import annotations

from typing import Any, Optional

import db
from auth_service import ForbiddenError, NotFoundError, require_role
from registration_service import ValidationError

ROLE_ADMIN = "admin"


class AdminError(RuntimeError):
    """管理员只读汇总相关基础错误。"""


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------


def _require_admin(user: dict[str, Any]) -> None:
    """校验当前会话用户为管理员；否则抛出 ForbiddenError。"""
    require_role(user, ROLE_ADMIN)


def _parse_activity_id(activity_id: Any) -> int:
    """严格解析活动 ID：仅接受正整数。非法则抛 ValidationError。"""
    raw = str(activity_id).strip() if activity_id is not None else ""
    if not raw.isdigit():
        raise ValidationError("活动标识不合法", fields={"activity_id": "活动标识不合法"})
    value = int(raw)
    if value <= 0:
        raise ValidationError("活动标识不合法", fields={"activity_id": "活动标识不合法"})
    return value


def _summary_row_to_dict(row: Any) -> dict[str, Any]:
    """把 activity_read_summary 视图行转换为公开 dict。"""
    keys = row.keys()
    data: dict[str, Any] = {
        "id": row["id"],
        "title": row["title"],
    }
    if "owner_username" in keys:
        data["owner_username"] = row["owner_username"]
    elif "owner" in keys:
        data["owner_username"] = row["owner"]
    elif "username" in keys:
        data["owner_username"] = row["username"]
    else:
        data["owner_username"] = ""
    data["status"] = row["status"]
    data["starts_at"] = row["starts_at"]
    data["location"] = row["location"] if "location" in keys else ""
    data["description"] = row["description"] if "description" in keys else ""
    count_key = "registration_count" if "registration_count" in keys else "count"
    data["registration_count"] = int(row[count_key] or 0)
    if "created_at" in keys:
        data["created_at"] = row["created_at"]
    if "published_at" in keys:
        data["published_at"] = row["published_at"]
    return data


# ---------------------------------------------------------------------------
# 只读查询接口
# ---------------------------------------------------------------------------


def list_all_activities(user: dict[str, Any], db_path: Optional[str] = None) -> list[dict[str, Any]]:
    """管理员只读查看全部活动与报名人数汇总。

    仅查询 activity_read_summary 视图（activities LEFT JOIN registrations COUNT）。
    返回按活动 id 升序排列的列表。
    """
    _require_admin(user)
    rows = db.query_all(
        "SELECT * FROM activity_read_summary ORDER BY id ASC",
        (),
        db_path,
    )
    return [_summary_row_to_dict(r) for r in rows]


def get_activity_summary(
    user: dict[str, Any], activity_id: Any, db_path: Optional[str] = None
) -> dict[str, Any]:
    """管理员只读查看单个活动的汇总详情与报名学生摘要。

    返回字段：活动基本信息、registration_count、students 列表。
    活动不存在抛 NotFoundError；非管理员抛 ForbiddenError。
    """
    _require_admin(user)
    aid = _parse_activity_id(activity_id)

    row = db.query_one(
        "SELECT * FROM activity_read_summary WHERE id = ?",
        (aid,),
        db_path,
    )
    if row is None:
        raise NotFoundError("活动不存在")

    data = _summary_row_to_dict(row)

    student_rows = db.query_all(
        """
        SELECT u.id AS student_id, u.username, u.display_name, r.registered_at
        FROM registrations r
        JOIN users u ON u.id = r.student_id
        WHERE r.activity_id = ?
        ORDER BY r.registered_at ASC, r.id ASC
        """,
        (aid,),
        db_path,
    )
    data["students"] = [
        {
            "student_id": r["student_id"],
            "username": r["username"],
            "display_name": r["display_name"],
            "registered_at": r["registered_at"],
        }
        for r in student_rows
    ]
    data["registration_count"] = len(data["students"]) if not data.get("registration_count") else data["registration_count"]
    return data


__all__ = [
    "AdminError",
    "ROLE_ADMIN",
    "list_all_activities",
    "get_activity_summary",
]

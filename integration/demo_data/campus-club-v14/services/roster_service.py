"""负责人报名名单服务：名单查询、关键词筛选与打印页数据。

职责：
- list_roster(headers, activity_id, q): 负责人查看本人活动报名名单，
  支持按学生账号或显示姓名关键词筛选；非 owner 或非 club_leader 返回 403，
  活动不存在返回 404，空名单返回 items=[]、total=0。
- build_print_view(headers, activity_id, q): 打印页所需的只读数据，
  含活动名称、当前筛选后的名单与打印时间，不写库。

校验链顺序：会话校验 → 角色校验 → owner 校验 → 活动存在性 → 名单读取。
本模块只读，不开启写事务。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Optional

from db import read_connection
from validation import (
    ApiError,
    ERROR_NOT_FOUND,
    ERROR_UNAVAILABLE,
    get_session_id,
    require_business_rule,
    require_owner,
    require_role,
)

_LEADER_ROLE = "club_leader"
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S"
_PRINT_TIME_FORMAT = "%Y-%m-%d %H:%M"


def _coerce_int(value: Any) -> Optional[int]:
    """把路径参数安全转为正整数；无法解析返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            parsed = int(text)
            return parsed if parsed > 0 else None
    return None


def _load_leader(headers: object) -> dict[str, Any]:
    """统一校验链：会话校验 → 角色校验，返回负责人用户字典。

    这里延迟导入 auth_service，避免与 auth_service 形成循环导入。
    """
    from services.auth_service import load_session  # 局部导入，避免循环依赖

    session_id = get_session_id(headers)
    if not session_id:
        raise ApiError(401, "请先登录")
    user = load_session(session_id)
    if not user:
        raise ApiError(401, "会话已失效，请重新登录")
    require_role(user, (_LEADER_ROLE,))
    return user


def _fetch_activity(conn: sqlite3.Connection, activity_id: int) -> Optional[sqlite3.Row]:
    row = conn.execute(
        "SELECT id, owner_id, title, status FROM activities WHERE id = ?",
        (activity_id,),
    ).fetchone()
    return row


def _normalize_query(q: Any) -> str:
    if not isinstance(q, str):
        return ""
    return q.strip()


def _filter_items(items: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """按账号或显示姓名做不区分大小写的子串匹配；查询为空返回全部。"""
    if not query:
        return items
    needle = query.casefold()
    matched = []
    for item in items:
        username = str(item.get("username", "")).casefold()
        display_name = str(item.get("display_name", "")).casefold()
        if needle in username or needle in display_name:
            matched.append(item)
    return matched


def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "student_id": row["student_id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "registered_at": row["registered_at"],
    }


def _fetch_roster_items(conn: sqlite3.Connection, activity_id: int) -> list[dict[str, Any]]:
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
        (activity_id,),
    ).fetchall()
    return [_row_to_item(row) for row in rows]


def _load_roster_data(
    headers: object, activity_id: Any, q: Any
) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """共享实现：执行校验链并读取名单，返回 (activity, items, normalized_query)。"""
    parsed_id = _coerce_int(activity_id)
    require_business_rule(
        parsed_id is not None,
        404,
        "活动不存在",
    )
    user = _load_leader(headers)
    query = _normalize_query(q)

    try:
        with read_connection() as conn:
            row = _fetch_activity(conn, parsed_id)
            require_business_rule(row is not None, 404, "活动不存在")
            require_owner(user, row["owner_id"])
            items = _fetch_roster_items(conn, parsed_id)
            activity = {
                "id": row["id"],
                "title": row["title"],
                "status": row["status"],
            }
    except ApiError:
        raise
    except sqlite3.OperationalError as exc:
        raise ApiError(503, "数据库繁忙，请稍后重试", code=ERROR_UNAVAILABLE) from exc

    return activity, _filter_items(items, query), query


def list_roster(headers: object, activity_id: Any, q: Any = "") -> dict[str, Any]:
    """返回负责人本人活动的报名名单。

    返回结构：{"activity": {"id", "title", "status"}, "total": int, "items": [...]}。
    未登录 401；非负责人或非 owner 403；活动不存在 404。
    """
    activity, items, _ = _load_roster_data(headers, activity_id, q)
    return {
        "activity": activity,
        "total": len(items),
        "items": items,
    }


def build_print_view(headers: object, activity_id: Any, q: Any = "") -> dict[str, Any]:
    """返回浏览器打印页所需的只读数据。

    包含活动名称、当前筛选后的名单与打印时间（YYYY-MM-DD HH:mm）。
    空名单返回 items=[]，由渲染层输出空名单说明；不写库。
    """
    activity, items, query = _load_roster_data(headers, activity_id, q)
    printed_at = datetime.now().strftime(_PRINT_TIME_FORMAT)
    return {
        "activity": activity,
        "items": items,
        "total": len(items),
        "query": query,
        "printed_at": printed_at,
    }


# 供路由层在未命中时使用：本模块错误码复用 validation 常量，不另行定义。
__all__ = [
    "list_roster",
    "build_print_view",
    "ERROR_NOT_FOUND",
    "ERROR_UNAVAILABLE",
]

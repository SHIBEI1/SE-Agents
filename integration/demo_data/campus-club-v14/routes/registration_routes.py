"""报名相关 JSON 路由。

职责：
- POST /api/activities/{id}/registrations：学生报名已发布活动。
- GET  /api/me/registrations：当前学生的报名记录。

契约：
- handle(method, full_path, headers, raw_body) -> Optional[Response]，
  Response 为 (status, headers, body) 三元组，headers 为 [(name, value), ...]。
- 本模块未命中时返回 None，交由后续子路由（如 routes/roster_routes.py 的 GET 名单查询）继续分发。
- 动态段 {id} 必须为纯数字；路径 405 语义由路由汇总模块统一处理，本模块方法不匹配时返回 None。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from services.registration_service import (
    ERROR_VALIDATION,
    list_my_registrations,
    register_activity,
)
from validation import (
    ApiError,
    error_response,
    json_response,
    ok_payload,
)

# 统一响应类型别名： (status, headers, body)
Response = tuple[int, list[tuple[str, str]], bytes]

# 仅匹配单段数字 ID，避免通配吞掉兄弟静态路由（/api/activities/mine、/api/activities/published）。
_ACTIVITY_REGISTRATIONS_RE = re.compile(r"^/api/activities/(\d+)/registrations$")
_ME_REGISTRATIONS_PATH = "/api/me/registrations"

ERROR_BAD_REQUEST = "400 BAD_REQUEST"


def _strip_query(path: str) -> str:
    """剥离查询串，仅用于路径匹配；转发需保留原始 full_path。"""
    return path.split("?", 1)[0]


def _parse_activity_id(raw_id: str) -> int:
    """将路径段的数字 ID 转为 int（正则已保证为纯数字）。"""
    try:
        return int(raw_id)
    except (TypeError, ValueError):
        raise ApiError(
            422,
            "活动标识不合法",
            fields={"activity_id": "活动标识必须为正整数"},
            code=ERROR_VALIDATION,
        ) from None


def handle(
    method: str,
    full_path: str,
    headers: Any,
    raw_body: bytes,
) -> Optional[Response]:
    """分发报名相关路由；未命中返回 None。

    - POST /api/activities/{id}/registrations
    - GET  /api/me/registrations
    """
    if not isinstance(method, str):
        return None
    verb = method.upper()
    pure_path = _strip_query(full_path or "") if isinstance(full_path, str) else ""

    try:
        # GET /api/me/registrations
        if pure_path == _ME_REGISTRATIONS_PATH:
            if verb != "GET":
                # 方法不匹配交由汇总模块统一处理 405/404
                return None
            data = list_my_registrations(headers)
            return json_response(200, ok_payload(data))

        # POST /api/activities/{id}/registrations
        match = _ACTIVITY_REGISTRATIONS_RE.match(pure_path)
        if match is not None:
            if verb != "POST":
                # 例如 GET 名单查询由 routes/roster_routes.py 负责，返回 None 继续分发
                return None
            activity_id = _parse_activity_id(match.group(1))
            data = register_activity(headers, activity_id)
            return json_response(201, ok_payload(data))

        return None
    except ApiError as err:
        return error_response(err)


# 供路由汇总模块与入口按统一命名调用。
handle_api_request = handle
dispatch = handle
handle_request = handle


def register_routes() -> list[str]:
    """返回本模块承载的路径前缀，供路由汇总模块登记。"""
    return [
        "/api/activities/{id}/registrations",
        "/api/me/registrations",
    ]


__all__ = [
    "ERROR_BAD_REQUEST",
    "ERROR_VALIDATION",
    "handle",
    "handle_api_request",
    "dispatch",
    "handle_request",
    "register_routes",
]

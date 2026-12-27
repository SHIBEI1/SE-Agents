"""活动路由模块。

覆盖接口：
- POST /api/activities
- GET  /api/activities/mine
- PUT  /api/activities/{id}
- POST /api/activities/{id}/publish
- GET  /api/activities/published

契约：所有处理函数返回 (status, headers, body) 三元组；未命中本模块返回 None，
交由 routes/__init__.py 汇总模块继续分发。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from validation import (
    ApiError,
    ERROR_BAD_REQUEST,
    json_bytes,
    json_response,
    error_response,
    ok_payload,
    parse_json_body,
    require_json_object,
)

from services import activity_service
from services import registration_service

Response = tuple[int, list[tuple[str, str]], bytes]

# 动态路径：仅匹配纯数字活动 ID，避免吞掉兄弟静态路由。
_ID = r"(?P<activity_id>\d+)"
_COLLECTION_RE = re.compile(r"^/api/activities$")
_MINE_RE = re.compile(r"^/api/activities/mine$")
_PUBLISHED_RE = re.compile(r"^/api/activities/published$")
_ITEM_RE = re.compile(r"^/api/activities/" + _ID + r"$")
_PUBLISH_RE = re.compile(r"^/api/activities/" + _ID + r"/publish$")

_JSON_HEADERS = [("Content-Type", "application/json; charset=utf-8")]


def _strip_query(path: str) -> str:
    return path.split("?", 1)[0]


def _read_json_object(raw_body: Any) -> dict[str, Any]:
    """解析 JSON 请求体为对象；失败抛 ApiError(400)。"""
    try:
        parsed = parse_json_body(raw_body)
    except ApiError:
        raise
    except Exception as exc:  # 解析失败统一转 400
        raise ApiError(400, "请求体不是合法 JSON", code=ERROR_BAD_REQUEST) from exc
    return require_json_object(parsed)


def _activity_response(status: int, data: Any) -> Response:
    payload = ok_payload(data)
    return (status, list(_JSON_HEADERS), json_bytes(payload))


def handle(method: str, full_path: str, headers: Any, raw_body: Any) -> Optional[Response]:
    """按方法与路径分发；未命中返回 None。"""
    method = (method or "").upper()
    pure_path = _strip_query(full_path or "")

    try:
        if _COLLECTION_RE.match(pure_path):
            if method == "POST":
                body = _read_json_object(raw_body)
                data = activity_service.create_activity(headers, body)
                return _activity_response(201, data)
            return None

        if _MINE_RE.match(pure_path):
            if method == "GET":
                data = activity_service.list_my_activities(headers)
                return _activity_response(200, data)
            return None

        if _PUBLISHED_RE.match(pure_path):
            if method == "GET":
                data = registration_service.list_published_activities(headers)
                return _activity_response(200, data)
            return None

        m = _ITEM_RE.match(pure_path)
        if m:
            if method == "PUT":
                activity_id = int(m.group("activity_id"))
                body = _read_json_object(raw_body)
                data = activity_service.update_activity(headers, activity_id, body)
                return _activity_response(200, data)
            return None

        m = _PUBLISH_RE.match(pure_path)
        if m:
            if method == "POST":
                activity_id = int(m.group("activity_id"))
                data = activity_service.publish_activity(headers, activity_id)
                return _activity_response(200, data)
            return None

        return None

    except ApiError as err:
        return error_response(err)


def register_routes() -> list[str]:
    """供路由汇总模块登记本模块覆盖的路径模式。"""
    return [
        "/api/activities",
        "/api/activities/mine",
        "/api/activities/published",
        "/api/activities/{id}",
        "/api/activities/{id}/publish",
    ]


def handle_api_request(method: str, full_path: str, headers: Any, raw_body: Any) -> Optional[Response]:
    return handle(method, full_path, headers, raw_body)


def dispatch(method: str, full_path: str, headers: Any, raw_body: Any) -> Optional[Response]:
    return handle(method, full_path, headers, raw_body)


def handle_request(method: str, full_path: str, headers: Any, raw_body: Any) -> Optional[Response]:
    return handle(method, full_path, headers, raw_body)


# 显式引用 json_response 避免未使用导入告警，同时保留统一响应构造可用性。
_ = json_response

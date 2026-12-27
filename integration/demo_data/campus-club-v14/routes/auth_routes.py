"""/api/register、/api/login、/api/logout、/api/me 路由与请求处理。

职责边界：
- 只负责 HTTP 层：解析 JSON 请求体、调用 services.auth_service、组装统一响应与 Set-Cookie。
- 会话服务返回裸 session_id 字符串，本模块用 security.build_session_cookie 拼装 Set-Cookie 头。
- 所有处理函数统一返回 (status, headers, body) 三元组，headers 为 [(name, value), ...] 列表。
- 请求方法不匹配时返回 None，交由 routes/__init__.py 继续分发或统一返回 405/404。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from security import (
    build_session_cookie,
    clear_session_cookie,
    get_session_id_from_headers,
)
from services import auth_service
from validation import (
    ApiError,
    ERROR_BAD_REQUEST,
    json_response,
    error_response,
    ok_payload,
    parse_json_body,
    require_json_object,
)

Response = tuple[int, list[tuple[str, str]], bytes]

_EXACT_ROUTES = {
    "/api/register": {"POST": "register"},
    "/api/login": {"POST": "login"},
    "/api/logout": {"POST": "logout"},
    "/api/me": {"GET": "me"},
}

_JSON_HEADERS: list[tuple[str, str]] = [("Content-Type", "application/json; charset=utf-8")]


def _with_headers(response: Response, extra: list[tuple[str, str]]) -> Response:
    status, headers, body = response
    merged: list[tuple[str, str]] = [
        (name, value)
        for name, value in headers
        if name.lower() != "content-length"
    ]
    merged.extend(extra)
    return status, merged, body


def _read_json_object(raw_body: bytes) -> dict[str, Any]:
    """解析 JSON 请求体并确保顶层为对象；结构错误返回 400。"""
    try:
        parsed = parse_json_body(raw_body)
    except ApiError:
        raise
    except Exception as exc:  # 解析器抛出的非 ApiError 异常统一视为结构错误
        raise ApiError(400, "请求体不是合法 JSON", code=ERROR_BAD_REQUEST) from exc
    return require_json_object(parsed)


# ---------------------------------------------------------------------------
# 具体处理函数
# ---------------------------------------------------------------------------
def _handle_register(raw_body: bytes) -> Response:
    payload = _read_json_object(raw_body)
    user = auth_service.register_user(payload)
    return json_response(201, ok_payload(user))


def _handle_login(raw_body: bytes) -> Response:
    payload = _read_json_object(raw_body)
    result = auth_service.login_user(payload)
    cookie = build_session_cookie(result["session_id"], int(result["max_age_seconds"]))
    response = json_response(200, ok_payload(result["user"]))
    return _with_headers(response, [("Set-Cookie", cookie)])


def _handle_logout(headers: object, raw_body: bytes = b"") -> Response:
    session_id = get_session_id_from_headers(headers)
    auth_service.logout_session(session_id)
    response = json_response(200, ok_payload({"logged_out": True}))
    return _with_headers(response, [("Set-Cookie", clear_session_cookie())])


def _handle_me(headers: object) -> Response:
    user = auth_service.get_me(headers)
    return json_response(200, ok_payload(user))


# ---------------------------------------------------------------------------
# 分发入口
# ---------------------------------------------------------------------------
def handle_api_request(
    method: str,
    pure_path: str,
    headers: object,
    raw_body: bytes,
) -> Optional[Response]:
    """处理认证相关 API。

    pure_path 为已剥离查询串的路径。未命中或方法不匹配时返回 None，
    以便汇总路由继续匹配其它子路由（例如 /api/me/registrations 由报名路由处理）。
    """
    route_map = _EXACT_ROUTES.get(pure_path)
    if route_map is None:
        return None
    handler_name = route_map.get(method.upper())
    if handler_name is None:
        return None

    try:
        if handler_name == "register":
            return _handle_register(raw_body)
        if handler_name == "login":
            return _handle_login(raw_body)
        if handler_name == "logout":
            return _handle_logout(headers, raw_body)
        return _handle_me(headers)
    except ApiError as err:
        return error_response(err)


def register_routes() -> list[str]:
    """返回本模块负责的路由前缀，供汇总路由做匹配优化（仅描述性）。"""
    return list(_EXACT_ROUTES.keys())


# ---------------------------------------------------------------------------
# 兼容别名：routes/__init__.py 若按 register_routes 约定查找，可直接调用
# ---------------------------------------------------------------------------
def handle(method: str, pure_path: str, headers: object, raw_body: bytes) -> Optional[Response]:
    return handle_api_request(method, pure_path, headers, raw_body)


def dispatch(method: str, pure_path: str, headers: object, raw_body: bytes) -> Optional[Response]:
    return handle_api_request(method, pure_path, headers, raw_body)


def handle_request(method: str, pure_path: str, headers: object, raw_body: bytes) -> Optional[Response]:
    return handle_api_request(method, pure_path, headers, raw_body)


__all__ = [
    "handle_api_request",
    "handle",
    "dispatch",
    "handle_request",
    "register_routes",
]

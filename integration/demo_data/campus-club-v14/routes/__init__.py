"""路由汇总/分发模块。

职责：
- 显式导入并依次调用全部子路由模块的分发入口，避免静默跳过。
- 统一返回 (status, headers, body) 三元组；headers 为 [(name, value), ...] 二元组列表。
- 保留原始 full_path（含查询串）向下转发；仅在匹配前剥离查询串用于路径判定。
- 所有子路由未命中时：若路径存在但方法不支持返回 405，否则返回 404。
- 依赖顺序：本模块排在所有子路由之后，被 app.py 调用。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from validation import (
    ApiError,
    ERROR_BAD_REQUEST,
    ERROR_NOT_FOUND,
    error_response,
    json_response,
    ok_payload,
)

from routes import activity_routes
from routes import admin_routes
from routes import auth_routes
from routes import page_routes
from routes import registration_routes
from routes import roster_routes

Response = tuple[int, list[tuple[str, str]], bytes]

_JSON_HEADERS: list[tuple[str, str]] = [("Content-Type", "application/json; charset=utf-8")]


def _strip_query(path: str) -> str:
    """仅用于路径匹配；向下转发必须保留原始 full_path。"""
    return (path or "").split("?", 1)[0]


def _dispatch_child(
    module: Any,
    method: str,
    full_path: str,
    headers: Any,
    raw_body: bytes,
) -> Optional[Response]:
    """调用单个子路由模块的分发入口，兼容不同命名。

    子路由统一返回三元组或 None；若返回非期望类型则视为未命中，避免入口解包异常。
    """
    for name in ("handle_api_request", "handle", "dispatch", "handle_request"):
        fn = getattr(module, name, None)
        if callable(fn):
            result = fn(method, full_path, headers, raw_body)
            if result is None:
                return None
            if isinstance(result, tuple) and len(result) == 3:
                return result
            return None
    return None


def _collect_routes() -> list[str]:
    """汇总各子模块声明的路径模式（仅用于自检与诊断）。"""
    routes: list[str] = []
    for module in (
        auth_routes,
        activity_routes,
        registration_routes,
        roster_routes,
        admin_routes,
        page_routes,
    ):
        register = getattr(module, "register_routes", None)
        if callable(register):
            try:
                declared = register()
            except Exception:
                continue
            if isinstance(declared, (list, tuple)):
                routes.extend(str(item) for item in declared)
    return routes


def _method_not_allowed(method: str, allowed: list[str]) -> Response:
    """构造 405 响应：统一 JSON envelope，并附带 Allow 头。"""
    err = ApiError(
        405,
        "请求方法不被允许",
        code="405 METHOD_NOT_ALLOWED",
    )
    status, headers, body = error_response(err)
    cleaned = [
        (name, value) for name, value in headers if name.lower() != "allow"
    ]
    cleaned.append(("Allow", ", ".join(sorted(set(allowed)))))
    return status, cleaned, body


def _not_found() -> Response:
    err = ApiError(404, "资源不存在", code=ERROR_NOT_FOUND)
    return error_response(err)


def _bad_request() -> Response:
    err = ApiError(400, "请求路径不合法", code=ERROR_BAD_REQUEST)
    return error_response(err)


def _json_output(payload: dict[str, Any], status: int = 200) -> Response:
    status_value, headers, body = json_response(status, payload)
    if not any(name.lower() == "content-type" for name, _ in headers):
        headers = list(headers) + list(_JSON_HEADERS)
    return status_value, headers, body


# ---------------------------------------------------------------------------
# 路径允许方法表：用于在所有子路由都未命中时区分 405 与 404。
# 仅包含确实由 API 子路由承接的路径；页面路径不参与 405 判定。
# ---------------------------------------------------------------------------
_API_METHODS: list[tuple[re.Pattern[str], dict[str, str]]] = [
    (re.compile(r"^/api/register$"), {"POST": "POST"}),
    (re.compile(r"^/api/login$"), {"POST": "POST"}),
    (re.compile(r"^/api/logout$"), {"POST": "POST"}),
    (re.compile(r"^/api/me$"), {"GET": "GET"}),
    (re.compile(r"^/api/me/registrations$"), {"GET": "GET"}),
    (re.compile(r"^/api/activities$"), {"POST": "POST"}),
    (re.compile(r"^/api/activities/mine$"), {"GET": "GET"}),
    (re.compile(r"^/api/activities/published$"), {"GET": "GET"}),
    (re.compile(r"^/api/activities/\d+$"), {"PUT": "PUT"}),
    (re.compile(r"^/api/activities/\d+/publish$"), {"POST": "POST"}),
    (
        re.compile(r"^/api/activities/\d+/registrations$"),
        {"GET": "GET", "POST": "POST"},
    ),
    (re.compile(r"^/api/admin/activities$"), {"GET": "GET"}),
    (re.compile(r"^/api/admin/activities/\d+$"), {"GET": "GET"}),
]


def _allowed_methods_for(pure_path: str) -> Optional[dict[str, str]]:
    for pattern, methods in _API_METHODS:
        if pattern.match(pure_path):
            return methods
    return None


def handle(
    method: str,
    full_path: str,
    headers: Any,
    raw_body: bytes,
) -> Response:
    """按顺序分发到子路由；全部未命中时返回 404 或 405。"""
    verb = (method or "").upper()
    pure_path = _strip_query(full_path)

    if not pure_path.startswith("/"):
        return _bad_request()

    # 子路由顺序：认证 → 活动 → 报名 → 名单（含打印） → 管理员 → 页面。
    # 名单路由必须排在 registration_routes 之后：同名路径 /api/activities/{id}/registrations
    # 的 POST 由 registration_routes 承接，GET 由 roster_routes 承接，两者均对不支持的
    # 方法返回 None，由后续子路由与汇总模块统一判定 405。
    for module in (
        auth_routes,
        activity_routes,
        registration_routes,
        roster_routes,
        admin_routes,
        page_routes,
    ):
        try:
            result = _dispatch_child(module, verb, full_path, headers, raw_body)
        except ApiError as err:
            return error_response(err)
        if result is not None:
            return result

    # 所有子路由均未命中：API 路径区分 405 与 404，页面路径统一 404。
    methods = _allowed_methods_for(pure_path)
    if methods is not None:
        if verb in methods:
            # 路径与方法都匹配但无人承接：视为未实现，返回 404 以避免伪造成功。
            return _not_found()
        return _method_not_allowed(verb, list(methods.keys()))

    return _not_found()


# 兼容入口：app.py 可按不同命名调用。
handle_api_request = handle
dispatch = handle
handle_request = handle


def register_routes() -> list[str]:
    """汇总所有子路由声明的路径模式，供自检。"""
    seen: list[str] = []
    for item in _collect_routes():
        if item not in seen:
            seen.append(item)
    return seen


__all__ = [
    "handle",
    "handle_api_request",
    "handle_request",
    "dispatch",
    "register_routes",
]


# 显式引用以避免未使用导入告警，同时保留统一 JSON 构造能力。
_ = (_json_output, ok_payload, json_response)

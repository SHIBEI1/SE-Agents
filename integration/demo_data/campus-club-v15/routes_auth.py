"""注册/登录/退出/me 与 /login 页面路由处理。

本模块只负责 HTTP 层的参数读取、统一响应拼装与 Cookie 头部设置，
业务规则全部委托给 auth_service / session / pages。
路由函数统一返回 (status, headers, body) 三元组，headers 为 [(name, value), ...]。
"""
from __future__ import annotations

import json
from typing import Any, Optional

from auth_service import (
    AuthError,
    ConflictError,
    CredentialsError,
    ForbiddenError,
    NotFoundError,
    UnauthenticatedError,
    ValidationError,
    current_user,
    login_user,
    register_user,
)
from db import BusyError
from pages import page_login
from session import (
    build_clear_session_cookie,
    build_session_cookie,
    delete_session_by_header,
)

RouterResult = tuple[int, list[tuple[str, str]], bytes]


# ---------------------------------------------------------------------------
# 响应构造辅助
# ---------------------------------------------------------------------------


def _json_headers(extra: Optional[list[tuple[str, str]]] = None) -> list[tuple[str, str]]:
    headers: list[tuple[str, str]] = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Cache-Control", "no-store"),
    ]
    if extra:
        headers.extend(extra)
    return headers


def _json_response(status: int, payload: dict[str, Any], extra_headers: Optional[list[tuple[str, str]]] = None) -> RouterResult:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, _json_headers(extra_headers), body


def _ok(status: int, data: Any, extra_headers: Optional[list[tuple[str, str]]] = None) -> RouterResult:
    return _json_response(status, {"ok": True, "data": data}, extra_headers)


def _error(status: int, code: str, message: str, fields: Optional[dict[str, str]] = None) -> RouterResult:
    err: dict[str, Any] = {"code": code, "message": message}
    if fields:
        err["fields"] = fields
    return _json_response(status, {"ok": False, "error": err})


def _error_from_auth(exc: AuthError) -> RouterResult:
    if isinstance(exc, ValidationError):
        return _error(422, exc.code, exc.message, exc.fields or None)
    if isinstance(exc, ConflictError):
        return _error(409, exc.code, exc.message, exc.fields or None)
    if isinstance(exc, CredentialsError):
        return _error(401, exc.code, exc.message, exc.fields or None)
    if isinstance(exc, UnauthenticatedError):
        return _error(401, exc.code, exc.message, exc.fields or None)
    if isinstance(exc, ForbiddenError):
        return _error(403, exc.code, exc.message, exc.fields or None)
    if isinstance(exc, NotFoundError):
        return _error(404, exc.code, exc.message, exc.fields or None)
    return _error(400, exc.code, exc.message, exc.fields or None)


def _busy_response() -> RouterResult:
    return _error(503, "503 BUSY", "系统繁忙，请稍后重试")


# ---------------------------------------------------------------------------
# 请求读取辅助
# ---------------------------------------------------------------------------


def _read_json_body(raw_body: bytes) -> Any:
    """把请求体解析为 JSON；空体返回 None，非法 JSON 抛 ValueError。

    不做二次字符串编码：调用方拿到的就是已解析的 dict/list。
    """
    if not raw_body:
        return None
    try:
        text = raw_body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("请求体不是有效的 UTF-8 文本") from exc
    text = text.strip()
    if not text:
        return None
    return json.loads(text)


def _as_payload_object(parsed: Any) -> dict[str, Any]:
    """请求体必须是 JSON 对象；否则返回空字典，由校验层逐字段报告缺失。"""
    if isinstance(parsed, dict):
        return parsed
    return {}


# ---------------------------------------------------------------------------
# 账号与会话 API
# ---------------------------------------------------------------------------


def handle_register(raw_body: bytes, db_path: Optional[str] = None) -> RouterResult:
    try:
        parsed = _read_json_body(raw_body)
    except (ValueError, json.JSONDecodeError):
        return _error(400, "400 BAD_REQUEST", "请求体必须为合法的 JSON 对象")
    payload = _as_payload_object(parsed)
    try:
        user = register_user(payload, db_path)
    except AuthError as exc:
        return _error_from_auth(exc)
    except BusyError:
        return _busy_response()
    return _ok(201, user)


def handle_login(raw_body: bytes, db_path: Optional[str] = None) -> RouterResult:
    try:
        parsed = _read_json_body(raw_body)
    except (ValueError, json.JSONDecodeError):
        return _error(400, "400 BAD_REQUEST", "请求体必须为合法的 JSON 对象")
    payload = _as_payload_object(parsed)
    try:
        user, session_id = login_user(payload, db_path)
    except AuthError as exc:
        return _error_from_auth(exc)
    except BusyError:
        return _busy_response()
    # 服务层返回裸 session_id 字符串，由路由层统一拼装 Set-Cookie。
    cookie_header = build_session_cookie(session_id)
    return _ok(200, user, [("Set-Cookie", cookie_header)])


def handle_logout(cookie_header: Optional[str], db_path: Optional[str] = None) -> RouterResult:
    try:
        delete_session_by_header(cookie_header, db_path)
    except BusyError:
        return _busy_response()
    clear_cookie = build_clear_session_cookie()
    return _ok(200, {"logged_out": True}, [("Set-Cookie", clear_cookie)])


def handle_me(cookie_header: Optional[str], db_path: Optional[str] = None) -> RouterResult:
    try:
        user = current_user(cookie_header, db_path)
    except AuthError as exc:
        return _error_from_auth(exc)
    except BusyError:
        return _busy_response()
    return _ok(200, user)


# ---------------------------------------------------------------------------
# 页面路由
# ---------------------------------------------------------------------------


def handle_login_page(cookie_header: Optional[str], db_path: Optional[str] = None) -> RouterResult:
    """GET /login 页面：已登录用户按其角色跳转，未登录渲染登录注册骨架。"""
    try:
        return page_login(cookie_header, db_path)
    except BusyError:
        return _error(503, "503 BUSY", "系统繁忙，请稍后重试")


# ---------------------------------------------------------------------------
# 路由注册
# ---------------------------------------------------------------------------

REGISTER_PATHS: dict[str, tuple[str, str]] = {
    "/api/register": ("POST", "register"),
    "/api/login": ("POST", "login"),
    "/api/logout": ("POST", "logout"),
    "/api/me": ("GET", "me"),
}


def match_api(method: str, path: str) -> Optional[str]:
    """匹配本模块负责的 API 路径，返回动作名；未命中返回 None。

    方法不匹配时也返回 None，交由路由汇总模块继续分发或统一给出 405。
    """
    entry = REGISTER_PATHS.get(path)
    if entry is None:
        return None
    expected_method, action = entry
    if method != expected_method:
        return None
    return action


def dispatch_api(method: str, path: str, raw_body: bytes, cookie_header: Optional[str], db_path: Optional[str] = None) -> Optional[RouterResult]:
    """按动作分发 API 请求；未命中返回 None。"""
    action = match_api(method, path)
    if action is None:
        return None
    if action == "register":
        return handle_register(raw_body, db_path)
    if action == "login":
        return handle_login(raw_body, db_path)
    if action == "logout":
        return handle_logout(cookie_header, db_path)
    if action == "me":
        return handle_me(cookie_header, db_path)
    return None

"""学生接口与页面路由：已发布活动列表、学生报名、我的报名与 /activities 页面。

职责边界：
- 本模块只做 HTTP 适配：解析请求、构造统一三元组响应、把服务层的异常映射为统一错误码。
- 业务规则（角色校验、唯一约束冲突、锁超时回滚）全部在 registration_service 中实现，不在路由层重复。
- 所有处理函数返回 RouterResult = tuple[int, list[tuple[str, str]], bytes]。
- 路径匹配严格使用纯路径；动态段仅匹配数字 ID；不属于本模块的路径统一返回 None，交由其他路由模块继续分发。
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import db
import pages
import registration_service as reg
from auth_service import get_session_user_from_header_safe

RouterResult = tuple[int, list[tuple[str, str]], bytes]

# 统一错误码常量表（与共享契约保持一致）。
ERROR_CODES: dict[str, str] = {
    "UNAUTHENTICATED": "401 UNAUTHENTICATED",
    "FORBIDDEN": "403 FORBIDDEN",
    "NOT_FOUND": "404 NOT_FOUND",
    "CONFLICT": "409 CONFLICT",
    "VALIDATION_ERROR": "422 VALIDATION_ERROR",
    "BAD_REQUEST": "400 BAD_REQUEST",
    "BUSY": "503 BUSY",
    "INTERNAL": "500 INTERNAL_ERROR",
}

_PUBLISHED_RE = re.compile(r"^/api/activities/published$")
_MINE_RE = re.compile(r"^/api/me/registrations$")
_REGISTRATIONS_RE = re.compile(r"^/api/activities/(\d+)/registrations$")


# ---------------------------------------------------------------------------
# 响应构造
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
    payload = {"ok": False, "error": {"code": code, "message": message}}
    if fields:
        payload["error"]["fields"] = fields
    return _json_response(status, payload)


def _busy_response() -> RouterResult:
    return _error(503, ERROR_CODES["BUSY"], "系统繁忙，请稍后重试")


def _unauthenticated() -> RouterResult:
    return _error(401, ERROR_CODES["UNAUTHENTICATED"], "未登录或会话已过期")


# ---------------------------------------------------------------------------
# 请求解析与会话
# ---------------------------------------------------------------------------


def _read_json_body(raw_body: Any) -> Any:
    """解析 JSON 请求体；已解析的 dict/list 直接返回，避免重复序列化。"""
    if isinstance(raw_body, (dict, list)):
        return raw_body
    if raw_body is None:
        return None
    if isinstance(raw_body, bytes):
        text = raw_body.decode("utf-8", errors="replace")
    elif isinstance(raw_body, str):
        text = raw_body
    else:
        return None
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _session_user(cookie_header: Optional[str], db_path: Optional[str]) -> Optional[dict[str, Any]]:
    """安全读取当前会话用户；任何异常均返回 None。"""
    try:
        return get_session_user_from_header_safe(cookie_header, db_path)
    except Exception:
        return None


def _error_from_registration(exc: Exception) -> RouterResult:
    if isinstance(exc, reg.ValidationError):
        return _error(422, ERROR_CODES["VALIDATION_ERROR"], exc.message, exc.fields)
    if isinstance(exc, reg.ConflictError):
        return _error(409, ERROR_CODES["CONFLICT"], exc.message)
    if isinstance(exc, reg.ForbiddenError):
        return _error(403, ERROR_CODES["FORBIDDEN"], exc.message)
    if isinstance(exc, reg.NotFoundError):
        return _error(404, ERROR_CODES["NOT_FOUND"], exc.message)
    if isinstance(exc, reg.RegistrationError):
        return _error(400, ERROR_CODES["BAD_REQUEST"], exc.message)
    if isinstance(exc, db.BusyError):
        return _busy_response()
    return _error(500, ERROR_CODES["INTERNAL"], "服务器内部错误")


# ---------------------------------------------------------------------------
# API 处理函数
# ---------------------------------------------------------------------------


def handle_list_published_activities(cookie_header: Optional[str], db_path: Optional[str]) -> RouterResult:
    """GET /api/activities/published ：返回全部已发布活动。"""
    user = _session_user(cookie_header, db_path)
    if not user:
        return _unauthenticated()
    try:
        items = reg.list_published_activities(user, db_path)
    except Exception as exc:
        return _error_from_registration(exc)
    return _ok(200, items)


def handle_list_my_registrations(cookie_header: Optional[str], db_path: Optional[str]) -> RouterResult:
    """GET /api/me/registrations ：返回当前学生的报名记录。"""
    user = _session_user(cookie_header, db_path)
    if not user:
        return _unauthenticated()
    try:
        items = reg.list_my_registrations(user, db_path)
    except Exception as exc:
        return _error_from_registration(exc)
    return _ok(200, items)


def handle_register_activity(activity_id: str, cookie_header: Optional[str], db_path: Optional[str]) -> RouterResult:
    """POST /api/activities/{id}/registrations ：当前学生报名活动。"""
    user = _session_user(cookie_header, db_path)
    if not user:
        return _unauthenticated()
    if not isinstance(activity_id, str) or not activity_id.isdigit():
        return _error(400, ERROR_CODES["BAD_REQUEST"], "活动标识无效")
    try:
        result = reg.register_activity(user, int(activity_id), db_path)
    except Exception as exc:
        return _error_from_registration(exc)
    return _ok(201, result)


# ---------------------------------------------------------------------------
# 页面路由
# ---------------------------------------------------------------------------


def handle_activities_page(cookie_header: Optional[str], db_path: Optional[str]) -> RouterResult:
    """GET /activities ：复用 pages.page_student_activities 的鉴权与模板渲染。"""
    return pages.page_student_activities(cookie_header, db_path)


# ---------------------------------------------------------------------------
# API 匹配与分发
# ---------------------------------------------------------------------------


def match_api(method: str, path: str) -> Optional[str]:
    """判断路径是否属于本模块 API；命中且方法匹配时返回处理标识。"""
    if not isinstance(path, str) or not path:
        return None
    pure = path.split("?", 1)[0]

    if _PUBLISHED_RE.match(pure):
        if method == "GET":
            return "list_published"
        return None

    if _MINE_RE.match(pure):
        if method == "GET":
            return "list_mine"
        return None

    if _REGISTRATIONS_RE.match(pure):
        if method == "POST":
            return "register"
        return None

    return None


def dispatch_api(method: str, path: str, raw_body: Any, cookie_header: Optional[str], db_path: Optional[str]) -> Optional[RouterResult]:
    """分销 /api/ 下的学生相关接口。未命中返回 None，交由后续模块继续分发。"""
    if not isinstance(path, str) or not path:
        return None
    pure = path.split("?", 1)[0]
    action = match_api(method, pure)
    if action is None:
        return None

    if action == "list_published":
        return handle_list_published_activities(cookie_header, db_path)
    if action == "list_mine":
        return handle_list_my_registrations(cookie_header, db_path)
    if action == "register":
        match = _REGISTRATIONS_RE.match(pure)
        if not match:
            return None
        return handle_register_activity(match.group(1), cookie_header, db_path)
    return None


# ---------------------------------------------------------------------------
# 页面路由分发
# ---------------------------------------------------------------------------


def dispatch_page(path: str, cookie_header: Optional[str], db_path: Optional[str]) -> Optional[RouterResult]:
    """分销 /activities 页面路由。未命中返回 None。"""
    if not isinstance(path, str) or not path:
        return None
    pure = path.split("?", 1)[0]
    if pure == "/activities":
        return handle_activities_page(cookie_header, db_path)
    return None

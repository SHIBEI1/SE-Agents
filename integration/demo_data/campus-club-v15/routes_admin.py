"""管理员只读汇总接口与 /admin、/admin/activities、/admin/activities/{id}、/admin/login 页面路由。

职责边界：
- 仅提供只读查询接口（GET /api/admin/activities、GET /api/admin/activities/{id}）。
- 管理员页面路由全部委托 pages.dispatch_page 完成（会话/角色判定与跳转）。
- 本模块不包含任何写路径；管理员调用任何 POST/PUT 写接口由各自路由模块按角色返回 403。
- 所有路由返回统一三元组 (status, headers, body)，headers 为 [(name, value), ...]。
- 未命中本模块的路径返回 None，交由 app.py 继续分发。
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import db
import pages
from admin_service import (
    AdminError,
    ROLE_ADMIN,
    get_activity_summary,
    list_all_activities,
)
from auth_service import (
    ForbiddenError,
    NotFoundError,
    UnauthenticatedError,
    _find_by_id,
)
from registration_service import ValidationError
from security import extract_session_id
from session import get_session_user

RouterResult = tuple[int, list[tuple[str, str]], bytes]

# 统一错误码常量表（与共享契约一致）。
ERROR_CODES: dict[str, str] = {
    "unauthorized": "401 UNAUTHENTICATED",
    "forbidden": "403 FORBIDDEN",
    "not_found": "404 NOT_FOUND",
    "conflict": "409 CONFLICT",
    "validation": "422 VALIDATION_ERROR",
    "bad_request": "400 BAD_REQUEST",
    "busy": "503 BUSY",
    "internal": "500 INTERNAL_ERROR",
}

# 路由正则：仅匹配纯路径。
_API_LIST_RE = re.compile(r"^/api/admin/activities$")
_API_DETAIL_RE = re.compile(r"^/api/admin/activities/(\d+)$")
_ADMIN_PAGE_RE = re.compile(r"^/admin(/.*)?$")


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


def _json_response(
    status: int,
    payload: dict[str, Any],
    extra_headers: Optional[list[tuple[str, str]]] = None,
) -> RouterResult:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, _json_headers(extra_headers), body


def _ok(status: int, data: Any, extra_headers: Optional[list[tuple[str, str]]] = None) -> RouterResult:
    return _json_response(status, {"ok": True, "data": data}, extra_headers)


def _error(
    status: int,
    code_key: str,
    message: str,
    fields: Optional[dict[str, str]] = None,
) -> RouterResult:
    error: dict[str, Any] = {
        "code": ERROR_CODES.get(code_key, code_key),
        "message": message,
    }
    if fields:
        error["fields"] = fields
    return _json_response(status, {"ok": False, "error": error})


def _unauthenticated() -> RouterResult:
    return _error(401, "unauthorized", "未登录或会话已过期，请先登录")


def _busy_response() -> RouterResult:
    return _error(503, "busy", "系统繁忙，请稍后重试")


# ---------------------------------------------------------------------------
# 会话辅助
# ---------------------------------------------------------------------------


def _session_user(cookie_header: Optional[str], db_path: Optional[str]) -> Optional[dict[str, Any]]:
    """安全读取当前会话用户；未登录或会话异常返回 None，不抛出。"""
    try:
        session_id = extract_session_id(cookie_header)
        if not session_id:
            return None
        return get_session_user(session_id, db_path)
    except Exception:
        return None


def _require_admin(user: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """直接检查角色；非管理员返回 None（由调用方返回 403）。"""
    if not isinstance(user, dict):
        return None
    if user.get("role") != ROLE_ADMIN:
        return None
    return user


# ---------------------------------------------------------------------------
# 错误映射
# ---------------------------------------------------------------------------


def _error_from_admin(exc: Exception) -> RouterResult:
    if isinstance(exc, ValidationError):
        fields = getattr(exc, "fields", None) or {}
        return _error(422, "validation", str(exc) or "字段校验失败", fields)
    if isinstance(exc, UnauthenticatedError):
        return _unauthenticated()
    if isinstance(exc, ForbiddenError):
        return _error(403, "forbidden", str(exc) or "无权访问")
    if isinstance(exc, NotFoundError):
        return _error(404, "not_found", str(exc) or "资源不存在")
    if isinstance(exc, db.BusyError):
        return _busy_response()
    return _error(500, "internal", "服务器内部错误")


# ---------------------------------------------------------------------------
# API 处理函数
# ---------------------------------------------------------------------------


def handle_list_admin_activities(cookie_header: Optional[str], db_path: Optional[str]) -> RouterResult:
    """GET /api/admin/activities：管理员只读查看全部活动与报名人数汇总。"""
    user = _session_user(cookie_header, db_path)
    if user is None:
        return _unauthenticated()
    admin_user = _require_admin(user)
    if admin_user is None:
        return _error(403, "forbidden", "仅管理员可访问活动汇总")
    try:
        data = list_all_activities(admin_user, db_path)
    except (AdminError, ForbiddenError, NotFoundError, ValidationError, db.BusyError) as exc:
        return _error_from_admin(exc)
    except Exception:
        return _error(500, "internal", "服务器内部错误")
    return _ok(200, data)


def handle_get_admin_activity(
    activity_id: str,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> RouterResult:
    """GET /api/admin/activities/{id}：管理员只读查看单个活动汇总与报名学生摘要。"""
    user = _session_user(cookie_header, db_path)
    if user is None:
        return _unauthenticated()
    admin_user = _require_admin(user)
    if admin_user is None:
        return _error(403, "forbidden", "仅管理员可访问活动汇总")
    raw_id = str(activity_id).strip() if activity_id is not None else ""
    if not raw_id.isdigit():
        return _error(422, "validation", "活动标识不合法", {"activity_id": "活动标识不合法"})
    try:
        data = get_activity_summary(admin_user, raw_id, db_path)
    except (AdminError, ForbiddenError, NotFoundError, ValidationError, db.BusyError) as exc:
        return _error_from_admin(exc)
    except Exception:
        return _error(500, "internal", "服务器内部错误")
    return _ok(200, data)


# ---------------------------------------------------------------------------
# API 路由匹配与分发
# ---------------------------------------------------------------------------


def match_api(method: str, path: str) -> Optional[str]:
    """匹配本模块 API 路由，返回路由名或 None。"""
    if not isinstance(method, str) or not isinstance(path, str):
        return None
    pure = path.split("?", 1)[0]
    if method == "GET" and _API_LIST_RE.match(pure):
        return "list_admin_activities"
    if method == "GET" and _API_DETAIL_RE.match(pure):
        return "get_admin_activity"
    return None


def dispatch_api(
    method: str,
    path: str,
    raw_body: Any,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> Optional[RouterResult]:
    """分发本模块 API 请求；未命中返回 None。"""
    if not isinstance(path, str) or not path:
        return None
    pure = path.split("?", 1)[0]
    if method == "GET" and _API_LIST_RE.match(pure):
        return handle_list_admin_activities(cookie_header, db_path)
    if method == "GET":
        match = _API_DETAIL_RE.match(pure)
        if match:
            return handle_get_admin_activity(match.group(1), cookie_header, db_path)
    return None


# ---------------------------------------------------------------------------
# 页面路由
# ---------------------------------------------------------------------------


def dispatch_page(
    path: str,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> Optional[RouterResult]:
    """分发 /admin 页面路由；未命中本模块返回 None，交由 app.py 继续分发。"""
    if not isinstance(path, str) or not path:
        return None
    pure = path.split("?", 1)[0]
    if not _ADMIN_PAGE_RE.match(pure):
        return None
    try:
        return pages.dispatch_page(pure, cookie_header, db_path)
    except Exception:
        return pages._server_error_page()


__all__ = [
    "ERROR_CODES",
    "RouterResult",
    "handle_list_admin_activities",
    "handle_get_admin_activity",
    "match_api",
    "dispatch_api",
    "dispatch_page",
]

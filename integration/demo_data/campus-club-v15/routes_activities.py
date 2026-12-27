"""负责人活动 CRUD/发布接口与 /leader/activities 页面路由。

路由约定：所有处理函数返回 (status, headers, body) 或 None，
headers 为 [(name, value), ...] 二元组列表。

模块职责：
- 处理 POST /api/activities、GET /api/activities/mine、
  PUT /api/activities/{id}、POST /api/activities/{id}/publish
- 处理 GET /leader/activities 页面路由

权限校验链（会话 → 角色 → owner → 业务规则）全部在服务端执行，
本模块不信任前端隐藏入口。
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import activity_service
import db
import pages
from session import get_session_user_from_header

# 路由处理结果类型：成功返回三元组，未命中返回 None。
RouterResult = tuple[int, list[tuple[str, str]], bytes]

# ---------------------------------------------------------------------------
# 常量与错误映射
# ---------------------------------------------------------------------------

ERROR_CODES: dict[int, str] = {
    400: "400 BAD_REQUEST",
    401: "401 UNAUTHENTICATED",
    403: "403 FORBIDDEN",
    404: "404 NOT_FOUND",
    409: "409 CONFLICT",
    422: "422 VALIDATION_ERROR",
    503: "503 BUSY",
}

# 负责人申请/编辑/发布接口使用的活动 ID 路径匹配（仅匹配 /api/activities/<id> 形式）。
_ACTIVITY_ITEM_RE = re.compile(r"^/api/activities/(\d+)$")
_PUBLISH_RE = re.compile(r"^/api/activities/(\d+)/publish$")


# ---------------------------------------------------------------------------
# 通用响应构造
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
    status: int, payload: dict[str, Any], extra_headers: Optional[list[tuple[str, str]]] = None
) -> RouterResult:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, _json_headers(extra_headers), body


def _ok(status: int, data: Any, extra_headers: Optional[list[tuple[str, str]]] = None) -> RouterResult:
    return _json_response(status, {"ok": True, "data": data}, extra_headers)


def _error(
    status: int,
    code: str,
    message: str,
    fields: Optional[dict[str, str]] = None,
) -> RouterResult:
    error: dict[str, Any] = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return _json_response(status, {"ok": False, "error": error})


def _busy_response() -> RouterResult:
    return _error(503, ERROR_CODES[503], "系统繁忙，请稍后重试")


def _read_json_body(raw_body: bytes) -> Any:
    """解析 JSON 请求体；空体返回 None，非法 JSON 抛 ValueError。"""
    if not raw_body:
        return None
    text = raw_body.decode("utf-8")
    if not text.strip():
        return None
    return json.loads(text)


# ---------------------------------------------------------------------------
# 会话读取（统一走 session 模块公开函数，仅用于 session_id 校验）
# ---------------------------------------------------------------------------


def _session_user(cookie_header: Optional[str], db_path: Optional[str]) -> Optional[dict[str, Any]]:
    """从 Cookie 请求头解析会话；过期或不存在返回 None。"""
    try:
        return get_session_user_from_header(cookie_header, db_path)
    except Exception:
        return None


def _unauthenticated() -> RouterResult:
    return _error(401, ERROR_CODES[401], "请先登录")


# ---------------------------------------------------------------------------
# 异常映射
# ---------------------------------------------------------------------------


def _error_from_activity(exc: Exception) -> RouterResult:
    if isinstance(exc, activity_service.ValidationError):
        return _error(422, ERROR_CODES[422], exc.message or "字段校验失败", exc.fields)
    if isinstance(exc, activity_service.ForbiddenError):
        return _error(403, ERROR_CODES[403], exc.message or "无权操作")
    if isinstance(exc, activity_service.NotFoundError):
        return _error(404, ERROR_CODES[404], exc.message or "活动不存在")
    if isinstance(exc, activity_service.ActivityError):
        return _error(400, ERROR_CODES[400], exc.message or "请求错误")
    return None  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# API 处理函数
# ---------------------------------------------------------------------------


def handle_create_activity(
    raw_body: bytes, cookie_header: Optional[str], db_path: Optional[str]
) -> RouterResult:
    user = _session_user(cookie_header, db_path)
    if user is None:
        return _unauthenticated()
    try:
        payload = _read_json_body(raw_body)
    except (ValueError, UnicodeDecodeError):
        return _error(400, ERROR_CODES[400], "请求体不是合法的 JSON")
    if payload is None:
        payload = {}
    try:
        created = activity_service.create_activity(user, payload, db_path)
    except db.BusyError:
        return _busy_response()
    except activity_service.ActivityError as exc:
        result = _error_from_activity(exc)
        if result is not None:
            return result
        return _error(500, "500 INTERNAL_ERROR", "创建活动失败")
    except Exception:
        return _error(500, "500 INTERNAL_ERROR", "创建活动失败")
    return _ok(201, created)


def handle_list_my_activities(
    cookie_header: Optional[str], db_path: Optional[str]
) -> RouterResult:
    user = _session_user(cookie_header, db_path)
    if user is None:
        return _unauthenticated()
    try:
        items = activity_service.list_my_activities(user, db_path)
    except db.BusyError:
        return _busy_response()
    except activity_service.ActivityError as exc:
        result = _error_from_activity(exc)
        if result is not None:
            return result
        return _error(500, "500 INTERNAL_ERROR", "加载活动列表失败")
    except Exception:
        return _error(500, "500 INTERNAL_ERROR", "加载活动列表失败")
    return _ok(200, items)


def handle_update_activity(
    activity_id: int, raw_body: bytes, cookie_header: Optional[str], db_path: Optional[str]
) -> RouterResult:
    user = _session_user(cookie_header, db_path)
    if user is None:
        return _unauthenticated()
    try:
        payload = _read_json_body(raw_body)
    except (ValueError, UnicodeDecodeError):
        return _error(400, ERROR_CODES[400], "请求体不是合法的 JSON")
    if payload is None:
        payload = {}
    try:
        updated = activity_service.update_activity(user, activity_id, payload, db_path)
    except db.BusyError:
        return _busy_response()
    except activity_service.ActivityError as exc:
        result = _error_from_activity(exc)
        if result is not None:
            return result
        return _error(500, "500 INTERNAL_ERROR", "更新活动失败")
    except Exception:
        return _error(500, "500 INTERNAL_ERROR", "更新活动失败")
    return _ok(200, updated)


def handle_publish_activity(
    activity_id: int, cookie_header: Optional[str], db_path: Optional[str]
) -> RouterResult:
    user = _session_user(cookie_header, db_path)
    if user is None:
        return _unauthenticated()
    try:
        published = activity_service.publish_activity(user, activity_id, db_path)
    except db.BusyError:
        return _busy_response()
    except activity_service.ActivityError as exc:
        result = _error_from_activity(exc)
        if result is not None:
            return result
        return _error(500, "500 INTERNAL_ERROR", "发布活动失败")
    except Exception:
        return _error(500, "500 INTERNAL_ERROR", "发布活动失败")
    return _ok(200, published)


# ---------------------------------------------------------------------------
# 路由匹配与分发
# ---------------------------------------------------------------------------


def match_api(method: str, path: str) -> Optional[str]:
    """判断方法+路径是否属于本模块 API；命中返回动作名，否则 None。"""
    pure = path.split("?", 1)[0]
    if method == "POST" and pure == "/api/activities":
        return "create"
    if method == "GET" and pure == "/api/activities/mine":
        return "mine"
    if method == "PUT" and _ACTIVITY_ITEM_RE.fullmatch(pure):
        return "update"
    if method == "POST" and _PUBLISH_RE.fullmatch(pure):
        return "publish"
    return None


def dispatch_api(
    method: str,
    path: str,
    raw_body: bytes,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> Optional[RouterResult]:
    """分发本模块 API；未命中返回 None 交由其他子路由继续处理。"""
    pure = path.split("?", 1)[0]
    action = match_api(method, pure)
    if action is None:
        return None
    if action == "create":
        return handle_create_activity(raw_body, cookie_header, db_path)
    if action == "mine":
        return handle_list_my_activities(cookie_header, db_path)
    match = _ACTIVITY_ITEM_RE.fullmatch(pure)
    if action == "update" and match is not None:
        return handle_update_activity(int(match.group(1)), raw_body, cookie_header, db_path)
    match = _PUBLISH_RE.fullmatch(pure)
    if action == "publish" and match is not None:
        return handle_publish_activity(int(match.group(1)), cookie_header, db_path)
    return None


# ---------------------------------------------------------------------------
# 页面路由
# ---------------------------------------------------------------------------


def handle_leader_activities_page(
    cookie_header: Optional[str], db_path: Optional[str]
) -> Optional[RouterResult]:
    """处理 GET /leader/activities 页面路由，复用 pages 模块模板与鉴权。"""
    try:
        return pages.page_leader_activities(cookie_header, db_path)
    except Exception:
        return pages._server_error_page()


def dispatch_page(
    path: str, cookie_header: Optional[str], db_path: Optional[str]
) -> Optional[RouterResult]:
    """分发 /leader/activities 页面；未命中返回 None。"""
    pure = path.split("?", 1)[0]
    if pure == "/leader/activities" or pure == "/leader/activities/":
        return handle_leader_activities_page(cookie_header, db_path)
    return None

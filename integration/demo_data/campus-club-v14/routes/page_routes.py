"""页面路由：/、/login、/activities、/leader/activities、/leader/activities/{id}、
/leader/activities/{id}/roster、/admin、/admin/activities、/admin/activities/{id}。

职责边界：
- 只读取 templates/*.html 静态骨架并返回；动态数据由页面 JS 调 /api/... 获取。
- 页面级鉴权：未登录访问受保护页面统一 302 跳转 /login；角色不符返回 403 页面。
- /activities/{id}/roster/print 由 routes/roster_routes.py 负责服务端渲染，本模块不重复注册。
- 路由统一返回 (status, headers, body) 三元组；headers 为 [(name, value), ...]。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from services.auth_service import load_session
from validation import (
    ApiError,
    ERROR_FORBIDDEN,
    ERROR_NOT_FOUND,
    ERROR_UNAUTHENTICATED,
    error_response,
    get_session_id,
)

Response = tuple[int, list[tuple[str, str]], bytes]

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"

_HTML_HEADERS: list[tuple[str, str]] = [
    ("Content-Type", "text/html; charset=utf-8"),
    ("Cache-Control", "no-store"),
]

_LOGIN_PATH = "/login"


# ---------------------------------------------------------------------------
# 路径工具
# ---------------------------------------------------------------------------
def _strip_query(path: str) -> str:
    """剥离查询串，仅用于页面路径匹配。"""
    return path.split("?", 1)[0]


# ---------------------------------------------------------------------------
# 模板读取
# ---------------------------------------------------------------------------
def _load_template(filename: str) -> bytes:
    """读取 templates/ 下的静态 HTML 骨架。"""
    path = TEMPLATES_DIR / filename
    try:
        return path.read_bytes()
    except OSError:
        return (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>页面不可用</title></head><body><p>页面模板缺失，请检查 templates/ 目录。</p>"
            "<p><a href=\"/\">返回首页</a></p></body></html>"
        ).encode("utf-8")


def _html_response(status: int, body: bytes) -> Response:
    return status, list(_HTML_HEADERS), body


def _render_page(filename: str) -> Response:
    return _html_response(200, _load_template(filename))


# ---------------------------------------------------------------------------
# 页面级鉴权
# ---------------------------------------------------------------------------
def _current_user(headers: Any) -> Optional[dict[str, Any]]:
    """读取 Cookie 中裸 session_id 并校验会话；无效返回 None。"""
    sid = get_session_id(headers)
    if not sid:
        return None
    return load_session(sid)


def _redirect_login() -> Response:
    headers = list(_HTML_HEADERS)
    headers.append(("Location", _LOGIN_PATH))
    return 302, headers, b""


def _forbidden_page() -> Response:
    body = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>无权访问</title>"
        "<link rel=\"stylesheet\" href=\"/static/styles.css\"></head>"
        "<body><main class=\"container\"><section class=\"card\">"
        "<h1>无权访问</h1><p>当前角色无权查看该页面。</p>"
        "<p><a class=\"btn btn-secondary\" href=\"/\">返回首页</a></p>"
        "</section></main></body></html>"
    ).encode("utf-8")
    return _html_response(403, body)


def _require_page_role(
    headers: Any, allowed_roles: tuple[str, ...], forbidden: bool = False
) -> Optional[Response]:
    """页面级校验：未登录 302 跳转 /login；角色不符返回 403 页面。

    返回 None 表示校验通过；返回 Response 表示应直接输出。
    """
    user = _current_user(headers)
    if user is None:
        return _redirect_login()
    if user.get("role") not in allowed_roles:
        return _forbidden_page()
    return None


# ---------------------------------------------------------------------------
# 路由匹配（页面）
# ---------------------------------------------------------------------------
_ACTIVITY_EDIT_RE = re.compile(r"^/leader/activities/(\d+)/?$")
_ROSTER_PAGE_RE = re.compile(r"^/leader/activities/(\d+)/roster/?$")
_ADMIN_DETAIL_RE = re.compile(r"^/admin/activities/(\d+)/?$")

_STUDENT_ROLES = ("student", "club_leader", "admin")
_LEADER_ROLES = ("club_leader",)
_ADMIN_ROLES = ("admin",)


def _handle_index() -> Response:
    return _render_page("index.html")


def _handle_login_page() -> Response:
    return _render_page("login.html")


def _handle_activities(headers: Any) -> Response:
    """学生活动列表页：仅学生可进入；负责人/管理员返回 403。"""
    denied = _require_page_role(headers, ("student",))
    if denied is not None:
        return denied
    return _render_page("activities.html")


def _handle_leader_activities(headers: Any) -> Response:
    denied = _require_page_role(headers, _LEADER_ROLES)
    if denied is not None:
        return denied
    return _render_page("leader_activities.html")


def _handle_leader_activity_edit(headers: Any, activity_id: str) -> Response:
    if not activity_id.isdigit():
        raise ApiError(404, "页面不存在", code=ERROR_NOT_FOUND)
    denied = _require_page_role(headers, _LEADER_ROLES)
    if denied is not None:
        return denied
    # 直达编辑页复用负责人管理页骨架，前端按路径 id 加载对应活动。
    return _render_page("leader_activities.html")


def _handle_leader_roster(headers: Any, activity_id: str) -> Response:
    if not activity_id.isdigit():
        raise ApiError(404, "页面不存在", code=ERROR_NOT_FOUND)
    denied = _require_page_role(headers, _LEADER_ROLES)
    if denied is not None:
        return denied
    return _render_page("roster.html")


def _handle_admin_root(headers: Any) -> Response:
    """GET /admin：未登录跳转 /login；已登录管理员跳转汇总页。"""
    user = _current_user(headers)
    if user is None:
        return _redirect_login()
    if user.get("role") != "admin":
        return _forbidden_page()
    headers_out = list(_HTML_HEADERS)
    headers_out.append(("Location", "/admin/activities"))
    return 302, headers_out, b""


def _handle_admin_activities(headers: Any) -> Response:
    denied = _require_page_role(headers, _ADMIN_ROLES)
    if denied is not None:
        return denied
    return _render_page("admin_activities.html")


def _handle_admin_activity_detail(headers: Any, activity_id: str) -> Response:
    if not activity_id.isdigit():
        raise ApiError(404, "页面不存在", code=ERROR_NOT_FOUND)
    denied = _require_page_role(headers, _ADMIN_ROLES)
    if denied is not None:
        return denied
    return _render_page("admin_activity_detail.html")


# ---------------------------------------------------------------------------
# 入口：handle(method, full_path, headers, raw_body)
# ---------------------------------------------------------------------------
def handle(
    method: str, full_path: str, headers: Any, raw_body: Any = b""
) -> Optional[Response]:
    """处理页面路径。未命中返回 None，交由后续路由继续分发。"""
    if method != "GET":
        return None

    pure = _strip_query(full_path)
    if not pure or not pure.startswith("/"):
        return None

    if pure == "/":
        return _handle_index()
    if pure == "/login":
        return _handle_login_page()
    if pure == "/activities":
        return _handle_activities(headers)
    if pure in ("/leader/activities", "/leader/activities/"):
        return _handle_leader_activities(headers)

    m = _ACTIVITY_EDIT_RE.match(pure)
    if m:
        return _handle_leader_activity_edit(headers, m.group(1))

    m = _ROSTER_PAGE_RE.match(pure)
    if m:
        return _handle_leader_roster(headers, m.group(1))

    if pure in ("/admin", "/admin/"):
        return _handle_admin_root(headers)
    if pure in ("/admin/activities", "/admin/activities/"):
        return _handle_admin_activities(headers)

    m = _ADMIN_DETAIL_RE.match(pure)
    if m:
        return _handle_admin_activity_detail(headers, m.group(1))

    return None


# ---------------------------------------------------------------------------
# 注册与别名（供 routes/__init__.py 统一调用）
def register_routes() -> list[str]:
    """声明本模块承担的页面路径（供路由汇总展示/核对）。"""
    return [
        "/",
        "/login",
        "/activities",
        "/leader/activities",
        "/leader/activities/{id}",
        "/leader/activities/{id}/roster",
        "/admin",
        "/admin/activities",
        "/admin/activities/{id}",
    ]


def dispatch(
    method: str, full_path: str, headers: Any, raw_body: Any = b""
) -> Optional[Response]:
    return handle(method, full_path, headers, raw_body)


def handle_request(
    method: str, full_path: str, headers: Any, raw_body: Any = b""
) -> Optional[Response]:
    return handle(method, full_path, headers, raw_body)


__all__ = [
    "handle",
    "register_routes",
    "dispatch",
    "handle_request",
    "ERROR_FORBIDDEN",
    "ERROR_NOT_FOUND",
    "ERROR_UNAUTHENTICATED",
    "error_response",
]

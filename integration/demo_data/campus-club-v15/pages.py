"""读取 templates/*.html 静态骨架并执行页面级鉴权跳转（仅页面路由，不含业务逻辑）。

职责边界：
- 页面模板均为纯静态 HTML 骨架，不含 Jinja2 控制语法；数据由页面 JS 调用 /api/... 渲染。
- 本模块只负责：把模板文件读成文本、按页面路由做会话/角色判定并决定跳转目标。
- 会话判定复用 auth_service 的服务端校验链，不自行解析 Cookie 或查询 sessions 表。
- 所有函数返回统一三元组 (status, headers, body)，headers 为 [(name, value), ...]。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from auth_service import get_session_user_from_header_safe

BASE_DIR: Path = Path(__file__).resolve().parent
TEMPLATE_DIR: Path = BASE_DIR / "templates"

# 公开页面模板文件（无需登录）。
PUBLIC_TEMPLATES: tuple[str, ...] = ("index.html", "login.html", "admin_login.html")

# 角色 → 默认着陆页，用于已登录用户访问 /login 时的跳转。
ROLE_LANDING: dict[str, str] = {
    "student": "/activities",
    "club_leader": "/leader/activities",
    "admin": "/admin/activities",
}

# 已发布/草稿等展示文案由前端渲染，这里只保留纯骨架定位用的正则。
_ROSTER_ROUTE_RE = re.compile(r"^/leader/activities/(\d+)/roster$")
_ADMIN_DETAIL_ROUTE_RE = re.compile(r"^/admin/activities/(\d+)$")
_ADMIN_ROUTE_RE = re.compile(r"^/admin(/.*)?$")


# ---------------------------------------------------------------------------
# 三元组响应构造（供 app.py 路由分发统一解包）
# ---------------------------------------------------------------------------


def _text_headers(content_type: str = "text/html; charset=utf-8") -> list[tuple[str, str]]:
    return [("Content-Type", content_type), ("Cache-Control", "no-store")]


def _html_response(body: str, status: int = 200) -> tuple[int, list[tuple[str, str]], bytes]:
    return status, _text_headers(), body.encode("utf-8")


def _redirect_response(location: str, status: int = 302) -> tuple[int, list[tuple[str, str]], bytes]:
    headers = [("Location", location), ("Cache-Control", "no-store"), ("Content-Type", "text/html; charset=utf-8")]
    body = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>跳转中</title></head><body>"
        f"<p>正在跳转到 <a href=\"{location}\">{location}</a> …</p>"
        "</body></html>"
    ).encode("utf-8")
    return status, headers, body


def _forbidden_page() -> tuple[int, list[tuple[str, str]], bytes]:
    body = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>无权访问</title>"
        "<style>body{font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
        "background:#F8FAFC;color:#0F172A;margin:0;padding:48px 16px;line-height:1.6}"
        ".card{max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;"
        "border-radius:10px;padding:24px}"
        "h1{font-size:1.25rem;margin:0 0 12px}"
        "p{color:#475569;margin:0 0 16px}"
        "a{color:#2563EB;text-decoration:none}a:hover{text-decoration:underline}"
        "</style></head><body><div class=\"card\">"
        "<h1>403 无权访问</h1>"
        "<p>当前账号没有访问该页面的权限。</p>"
        "<p><a href=\"/\">返回首页</a></p>"
        "</div></body></html>"
    ).encode("utf-8")
    return 403, _text_headers(), body


def _not_found_page() -> tuple[int, list[tuple[str, str]], bytes]:
    body = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>页面不存在</title>"
        "<style>body{font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
        "background:#F8FAFC;color:#0F172A;margin:0;padding:48px 16px;line-height:1.6}"
        ".card{max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;"
        "border-radius:10px;padding:24px}"
        "h1{font-size:1.25rem;margin:0 0 12px}"
        "p{color:#475569;margin:0 0 16px}"
        "a{color:#2563EB;text-decoration:none}a:hover{text-decoration:underline}"
        "</style></head><body><div class=\"card\">"
        "<h1>404 页面不存在</h1>"
        "<p>请检查地址是否正确。</p>"
        "<p><a href=\"/\">返回首页</a></p>"
        "</div></body></html>"
    ).encode("utf-8")
    return 404, _text_headers(), body


def _server_error_page() -> tuple[int, list[tuple[str, str]], bytes]:
    body = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>页面加载失败</title>"
        "<style>body{font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
        "background:#F8FAFC;color:#0F172A;margin:0;padding:48px 16px;line-height:1.6}"
        ".card{max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;"
        "border-radius:10px;padding:24px}"
        "h1{font-size:1.25rem;margin:0 0 12px}"
        "p{color:#475569;margin:0 0 16px}"
        "a{color:#2563EB;text-decoration:none}a:hover{text-decoration:underline}"
        "</style></head><body><div class=\"card\">"
        "<h1>500 页面加载失败</h1>"
        "<p>页面模板缺失或无法读取，请联系管理员。</p>"
        "<p><a href=\"/\">返回首页</a></p>"
        "</div></body></html>"
    ).encode("utf-8")
    return 500, _text_headers(), body


# ---------------------------------------------------------------------------
# 模板读取
# ---------------------------------------------------------------------------

def template_exists(name: str) -> bool:
    """判断模板文件是否存在（仅允许 templates 目录下的 .html 文件名）。"""
    if not name or "/" in name or "\\" in name or not name.endswith(".html"):
        return False
    return (TEMPLATE_DIR / name).is_file()


def read_template(name: str) -> str:
    """读取模板文本；文件名非法或缺失时抛出 FileNotFoundError。"""
    if not template_exists(name):
        raise FileNotFoundError(f"模板不存在：{name}")
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def render_template(name: str) -> tuple[int, list[tuple[str, str]], bytes]:
    """读取模板并返回统一三元组；缺失模板返回 500 页面。"""
    try:
        body = read_template(name)
    except (FileNotFoundError, OSError):
        return _server_error_page()
    return _html_response(body, 200)


# ---------------------------------------------------------------------------
# 会话辅助
# ---------------------------------------------------------------------------

def _current_user(cookie_header: Optional[str], db_path: Optional[str]) -> Optional[dict[str, Any]]:
    """安全读取当前会话用户；未登录或会话异常均返回 None，不抛出。"""
    try:
        return get_session_user_from_header_safe(cookie_header, db_path)
    except Exception:
        return None


def _role_of(user: Optional[dict[str, Any]]) -> str:
    if not isinstance(user, dict):
        return ""
    role = user.get("role")
    return role if isinstance(role, str) else ""


# ---------------------------------------------------------------------------
# 页面鉴权与跳转
# ---------------------------------------------------------------------------

def _guard_club_leader(user: Optional[dict[str, Any]]) -> Optional[tuple[int, list[tuple[str, str]], bytes]]:
    """负责人页面鉴权：未登录跳转登录页；非负责人返回 403 页面。"""
    if not user:
        return _redirect_response("/login")
    if _role_of(user) != "club_leader":
        return _forbidden_page()
    return None


def _guard_admin(user: Optional[dict[str, Any]]) -> Optional[tuple[int, list[tuple[str, str]], bytes]]:
    """管理员页面鉴权：未登录跳转管理员登录页；非管理员返回 403 页面。"""
    if not user:
        return _redirect_response("/admin/login")
    if _role_of(user) != "admin":
        return _forbidden_page()
    return None


def _guard_any_login(user: Optional[dict[str, Any]]) -> Optional[tuple[int, list[tuple[str, str]], bytes]]:
    """通用页面鉴权：未登录跳转登录页。"""
    if not user:
        return _redirect_response("/login")
    return None


# ---------------------------------------------------------------------------
# 各页面入口
# ---------------------------------------------------------------------------

def page_index(cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    """/ ：静态首页，提供登录入口与 /admin 后台入口链接。"""
    return render_template("index.html")


def page_login(cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    "/login ：登录注册页。已登录用户直接跳转到对应角色着陆页。"
    user = _current_user(cookie_header, db_path)
    if user:
        landing = ROLE_LANDING.get(_role_of(user))
        if landing:
            return _redirect_response(landing)
    return render_template("login.html")


def page_admin_login(cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    "/admin/login ：管理员登录入口页。已是管理员时跳转汇总页。"
    user = _current_user(cookie_header, db_path)
    if user and _role_of(user) == "admin":
        return _redirect_response("/admin/activities")
    return render_template("admin_login.html")


def page_student_activities(cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    "/activities ：学生活动列表与报名页（需登录）。"""
    guard = _guard_any_login(_current_user(cookie_header, db_path))
    if guard:
        return guard
    return render_template("activities.html")


def page_leader_activities(cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    "/leader/activities ：负责人活动管理页（需 club_leader）。"""
    guard = _guard_club_leader(_current_user(cookie_header, db_path))
    if guard:
        return guard
    return render_template("leader_activities.html")


def page_leader_roster(activity_id: str, cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    "/leader/activities/{id}/roster ：负责人名单与打印页（需 club_leader）。"""
    if not isinstance(activity_id, str) or not activity_id.isdigit():
        return _not_found_page()
    guard = _guard_club_leader(_current_user(cookie_header, db_path))
    if guard:
        return guard
    return render_template("leader_roster.html")


def page_admin_activities(cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    "/admin/activities ：管理员只读汇总页（需 admin）。"""
    guard = _guard_admin(_current_user(cookie_header, db_path))
    if guard:
        return guard
    return render_template("admin_activities.html")


def page_admin_activity_detail(activity_id: str, cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> tuple[int, list[tuple[str, str]], bytes]:
    "/admin/activities/{id} ：管理员只读详情页（需 admin）。"""
    if not isinstance(activity_id, str) or not activity_id.isdigit():
        return _not_found_page()
    guard = _guard_admin(_current_user(cookie_header, db_path))
    if guard:
        return guard
    return render_template("admin_activity_detail.html")


# ---------------------------------------------------------------------------
# 页面路由分发
# ---------------------------------------------------------------------------

def dispatch_page(path: str, cookie_header: Optional[str] = None, db_path: Optional[str] = None) -> Optional[tuple[int, list[tuple[str, str]], bytes]]:
    """按请求路径分发页面路由。

    仅匹配纯页面路径（已剥离查询串）。未命中返回 None，由 app.py 继续分发或统一返回 404。
    """
    if not isinstance(path, str) or not path:
        return None
    pure = path.split("?", 1)[0]

    if pure == "/":
        return page_index(cookie_header, db_path)
    if pure == "/login":
        return page_login(cookie_header, db_path)
    if pure == "/admin/login":
        return page_admin_login(cookie_header, db_path)
    if pure == "/activities":
        return page_student_activities(cookie_header, db_path)
    if pure == "/leader/activities":
        return page_leader_activities(cookie_header, db_path)
    if pure == "/admin/activities":
        return page_admin_activities(cookie_header, db_path)
    if pure == "/admin":
        # /admin 入口与 /admin/activities 一致，未登录由 _guard_admin 跳转 /admin/login。
        return page_admin_activities(cookie_header, db_path)

    match = _ROSTER_ROUTE_RE.match(pure)
    if match:
        return page_leader_roster(match.group(1), cookie_header, db_path)

    match = _ADMIN_DETAIL_ROUTE_RE.match(pure)
    if match:
        return page_admin_activity_detail(match.group(1), cookie_header, db_path)

    return None


def is_page_path(path: str) -> bool:
    """判断该路径是否属于页面路由（供 app.py 决定是否走页面分发）。"""
    if not isinstance(path, str) or not path:
        return False
    pure = path.split("?", 1)[0]
    if pure.startswith("/api/"):
        return False
    if pure.startswith("/static/"):
        return False
    if pure in ("/", "/login", "/admin/login", "/activities", "/leader/activities", "/admin/activities", "/admin"):
        return True
    if _ROSTER_ROUTE_RE.match(pure) or _ADMIN_DETAIL_ROUTE_RE.match(pure):
        return True
    return False

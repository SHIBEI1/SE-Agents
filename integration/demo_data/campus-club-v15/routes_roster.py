"""负责人名单接口、筛选与打印页路由。

职责：
- GET /api/activities/{id}/registrations?q= 负责人报名名单（JSON）。
- GET /activities/{id}/roster/print?q= 负责人名单浏览器打印页（HTML）。
- 统一返回 (status, headers, body)，headers 为 [(name, value), ...]。
- 会话与角色由 roster_service 校验；路由层只负责解析请求与组装响应。
"""

from __future__ import annotations

import html as html_lib
import re
from datetime import datetime
from typing import Any, Optional
from urllib.parse import parse_qs, unquote

import db
import roster_service
from roster_service import (
    ForbiddenError as RosterForbiddenError,
    NotFoundError as RosterNotFoundError,
    ValidationError as RosterValidationError,
)
from auth_service import get_session_user_from_header_safe

RouterResult = tuple[int, list[tuple[str, str]], bytes]

# ---------------------------------------------------------------------------
# 统一错误码（与项目其他路由模块保持一致）
# ---------------------------------------------------------------------------
ERROR_CODES: dict[str, str] = {
    "UNAUTHENTICATED": "401 UNAUTHENTICATED",
    "FORBIDDEN": "403 FORBIDDEN",
    "NOT_FOUND": "404 NOT_FOUND",
    "BAD_REQUEST": "400 BAD_REQUEST",
    "VALIDATION_ERROR": "422 VALIDATION_ERROR",
    "CONFLICT": "409 CONFLICT",
    "BUSY": "503 BUSY",
}

_API_ROSTER_RE = re.compile(r"^/api/activities/(\d+)/registrations$")
_PRINT_ROUTE_RE = re.compile(r"^/activities/(\d+)/roster/print$")


# ---------------------------------------------------------------------------
# 基础响应构造
# ---------------------------------------------------------------------------

def _json_headers(extra: Optional[list[tuple[str, str]]] = None) -> list[tuple[str, str]]:
    headers: list[tuple[str, str]] = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Cache-Control", "no-store"),
    ]
    if extra:
        headers.extend(extra)
    return headers


def _html_headers() -> list[tuple[str, str]]:
    return [
        ("Content-Type", "text/html; charset=utf-8"),
        ("Cache-Control", "no-store"),
    ]


def _json_response(
    status: int,
    payload: dict[str, Any],
    extra_headers: Optional[list[tuple[str, str]]] = None,
) -> RouterResult:
    import json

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
    return _error(401, "UNAUTHENTICATED", "请先登录")


def _busy_response() -> RouterResult:
    return _error(503, "BUSY", "系统繁忙，请稍后重试")


# ---------------------------------------------------------------------------
# 查询串解析
# ---------------------------------------------------------------------------

def _extract_query(path: str) -> dict[str, list[str]]:
    if "?" not in path:
        return {}
    raw = path.split("?", 1)[1]
    return parse_qs(raw, keep_blank_values=True)


def _query_first(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name)
    if not values:
        return ""
    return values[0]


def _pure_path(path: str) -> str:
    return path.split("?", 1)[0]


# ---------------------------------------------------------------------------
# 会话读取（安全；异常返回 None）
# ---------------------------------------------------------------------------

def _session_user(cookie_header: Optional[str], db_path: Optional[str]) -> Optional[dict[str, Any]]:
    try:
        return get_session_user_from_header_safe(cookie_header, db_path)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 错误映射
# ---------------------------------------------------------------------------

def _error_from_roster(exc: Exception) -> RouterResult:
    if isinstance(exc, RosterForbiddenError):
        return _error(403, "FORBIDDEN", str(exc) or "无权访问")
    if isinstance(exc, RosterNotFoundError):
        return _error(404, "NOT_FOUND", str(exc) or "活动不存在")
    if isinstance(exc, RosterValidationError):
        fields = getattr(exc, "fields", None) or None
        return _error(422, "VALIDATION_ERROR", str(exc) or "参数不合法", fields)
    if isinstance(exc, db.BusyError):
        return _busy_response()
    return _error(500, "INTERNAL_ERROR", "服务器内部错误")


# ---------------------------------------------------------------------------
# JSON 接口：GET /api/activities/{id}/registrations?q=
# ---------------------------------------------------------------------------

def handle_get_roster(
    activity_id: str,
    query: dict[str, list[str]],
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> RouterResult:
    user = _session_user(cookie_header, db_path)
    if not user:
        return _unauthenticated()
    keyword = _query_first(query, "q")
    try:
        data = roster_service.get_roster(user, activity_id, keyword or None, db_path)
    except Exception as exc:  # noqa: BLE001 - 统一映射到契约错误
        return _error_from_roster(exc)
    return _ok(200, data)


# ---------------------------------------------------------------------------
# 打印页 HTML 渲染
# ---------------------------------------------------------------------------

def _escape(value: Any) -> str:
    return html_lib.escape("" if value is None else str(value), quote=True)


def _format_print_time(now: Optional[datetime] = None) -> str:
    moment = now or datetime.now()
    return moment.strftime("%Y-%m-%d %H:%M")


def _render_print_page(
    activity: dict[str, Any],
    items: list[dict[str, Any]],
    keyword: str,
    print_time: str,
) -> bytes:
    title = _escape(activity.get("title") or "")
    location = _escape(activity.get("location") or "")
    starts_at = _escape(activity.get("starts_at") or "")
    keyword_text = _escape(keyword or "")

    rows_html_parts: list[str] = []
    for idx, item in enumerate(items, start=1):
        rows_html_parts.append(
            "<tr>"
            f"<td class=\"col-idx\">{idx}</td>"
            f"<td class=\"col-username\">{_escape(item.get('username'))}</td>"
            f"<td class=\"col-name\">{_escape(item.get('display_name'))}</td>"
            f"<td class=\"col-time\">{_escape(item.get('registered_at'))}</td>"
            "</tr>"
        )
    rows_html = "".join(rows_html_parts)

    if items:
        table_block = (
            "<table class=\"roster-table\" id=\"roster-table\">"
            "<thead><tr>"
            "<th class=\"col-idx\">序号</th>"
            "<th class=\"col-username\">学生账号</th>"
            "<th class=\"col-name\">姓名</th>"
            "<th class=\"col-time\">报名时间</th>"
            "</tr></thead>"
            f"<tbody>{rows_html}</tbody>"
            "</table>"
        )
    else:
        table_block = ""

        if keyword:
            empty_text = f"当前筛选条件下没有匹配的报名记录（关键词：{keyword_text}）。"
        else:
            empty_text = "该活动暂无报名记录。"
        table_block = f'<p class="empty-note" id="empty-state">{_escape(empty_text)}</p>'

    filter_note = ""
    if keyword:
        filter_note = (
            f'<p class="filter-note">筛选关键词：<strong>{keyword_text}</strong></p>'
        )

    body_html = (
        "<!DOCTYPE html>"
        "<html lang=\"zh-CN\">"
        "<head>"
        "<meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>报名名单 - {title}</title>"
        "<style>"
        ":root{--text-primary:#0F172A;--text-secondary:#475569;--border-subtle:#E2E8F0;"
        "--bg-surface:#FFFFFF;--bg-canvas:#F8FAFC;--accent:#2563EB;}"
        "*{box-sizing:border-box;}"
        "html,body{margin:0;padding:0;}"
        "body{font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
        "color:var(--text-primary);background:var(--bg-canvas);line-height:1.6;}"
        ".page{max-width:900px;margin:0 auto;padding:24px 16px 48px;}"
        "h1{font-size:1.375rem;margin:0 0 8px;}"
        ".activity-meta{display:flex;flex-wrap:wrap;gap:8px 24px;margin:0 0 4px;color:var(--text-secondary);font-size:.875rem;}"
        ".print-time{margin:8px 0 16px;color:var(--text-secondary);font-size:.875rem;"
        "font-variant-numeric:tabular-nums;}"
        ".filter-note{margin:0 0 12px;font-size:.875rem;color:var(--text-secondary);}"
        ".roster-table{width:100%;border-collapse:collapse;background:var(--bg-surface);"
        "border:1px solid var(--border-subtle);border-radius:8px;overflow:hidden;}"
        ".roster-table th,.roster-table td{padding:10px 12px;text-align:left;"
        "border-bottom:1px solid var(--border-subtle);font-size:.9rem;}"
        ".roster-table th{background:#F1F5F9;font-weight:600;color:var(--text-secondary);}"
        ".roster-table tr:last-child td{border-bottom:none;}"
        ".col-idx{width:64px;font-variant-numeric:tabular-nums;}"
        ".col-time{font-variant-numeric:tabular-nums;white-space:nowrap;}"
        ".empty-note{margin:16px 0;padding:16px;border:1px dashed var(--border-subtle);"
        "border-radius:8px;background:var(--bg-surface);color:var(--text-secondary);}"
        ".actions{display:flex;gap:12px;margin-top:20px;}"
        ".btn{appearance:none;border:1px solid var(--border-subtle);background:var(--bg-surface);"
        "color:var(--text-primary);padding:8px 16px;border-radius:8px;font-size:.9rem;cursor:pointer;}"
        ".btn-primary{background:var(--accent);border-color:var(--accent);color:#FFFFFF;}"
        ".btn:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px;}"
        "a{color:var(--accent);text-decoration:none;}a:hover{text-decoration:underline;}"
        "@media print{"
        "body{background:#FFFFFF;}"
        ".page{max-width:none;padding:0;}"
        ".actions,.no-print{display:none !important;}"
        ".roster-table{border-color:#94A3B8;}"
        "}"
        "@media (prefers-reduced-motion: reduce){*{transition:none !important;animation:none !important;}}"
        "</style>"
        "</head>"
        "<body>"
        "<div class=\"page\">"
        f"<h1>{title}</h1>"
        f'<p class=\"activity-meta\"><span>开始时间：{starts_at}</span><span>地点：{location}</span></p>'
        f'<p class=\"print-time\" id=\"print-time\">打印时间：<span id=\"print-time-value\">{_escape(print_time)}</span></p>'
        f"{filter_note}"
        f'<div id=\"print-area\">{table_block}</div>'
        '<div class=\"actions no-print\">'
        '<button type=\"button\" class=\"btn btn-primary\" id=\"btn-print\">打印</button>'
        '<button type=\"button\" class=\"btn\" id=\"btn-back\">返回名单页</button>'
        "</div>"
        "</div>"
        "<script>"
        "(function(){"
        "  var printBtn = document.getElementById('btn-print');"
        "  var backBtn = document.getElementById('btn-back');"
        "  if (printBtn) {"
        "    if (typeof window.print === 'function') {"
        "      printBtn.addEventListener('click', function(){ window.print(); });"
        "    } else {"
        "      printBtn.style.display = 'none';"
        "    }"
        "  }"
        "  if (backBtn) {"
        "    backBtn.addEventListener('click', function(){ window.history.back(); });"
        "  }"
        "})();"
        "</script>"
        "</body>"
        "</html>"
    )
    return body_html.encode("utf-8")


# ---------------------------------------------------------------------------
# 打印页路由：GET /activities/{id}/roster/print?q=
# ---------------------------------------------------------------------------

def handle_print_page(
    activity_id: str,
    query: dict[str, list[str]],
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> RouterResult:
    user = _session_user(cookie_header, db_path)
    if not user:
        location = "/login"
        headers = [
            ("Location", location),
            ("Cache-Control", "no-store"),
            ("Content-Type", "text/html; charset=utf-8"),
        ]
        body = (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>跳转中</title></head><body>"
            f"<p>正在跳转到 <a href=\"{location}\">登录页</a> …</p>"
            "</body></html>"
        ).encode("utf-8")
        return 302, headers, body

    if user.get("role") != roster_service.ROLE_CLUB_LEADER:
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
            "<p>当前账号没有访问该页面或打印名单的权限。</p>"
            "<p><a href=\"/\">返回首页</a></p>"
            "</div></body></html>"
        ).encode("utf-8")
        return 403, _html_headers(), body

    keyword = _query_first(query, "q")
    try:
        data = roster_service.get_roster(user, activity_id, keyword or None, db_path)
    except RosterNotFoundError:
        body = (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>活动不存在</title>"
            "<style>body{font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
            "background:#F8FAFC;color:#0F172A;margin:0;padding:48px 16px;line-height:1.6}"
            ".card{max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;"
            "border-radius:10px;padding:24px}"
            "h1{font-size:1.25rem;margin:0 0 12px}"
            "p{color:#475569;margin:0 0 16px}"
            "a{color:#2563EB;text-decoration:none}a:hover{text-decoration:underline}"
            "</style></head><body><div class=\"card\">"
            "<h1>404 活动不存在</h1>"
            "<p>未找到对应的活动记录。</p>"
            "<p><a href=\"/leader/activities\">返回活动管理</a></p>"
            "</div></body></html>"
        ).encode("utf-8")
        return 404, _html_headers(), body
    except RosterForbiddenError:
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
            "<p>无权访问该活动的报名名单。</p>"
            "<p><a href=\"/leader/activities\">返回活动管理</a></p>"
            "</div></body></html>"
        ).encode("utf-8")
        return 403, _html_headers(), body
    except RosterValidationError:
        body = (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>参数不合法</title>"
            "<style>body{font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
            "background:#F8FAFC;color:#0F172A;margin:0;padding:48px 16px;line-height:1.6}"
            ".card{max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;"
            "border-radius:10px;padding:24px}"
            "h1{font-size:1.25rem;margin:0 0 12px}"
            "p{color:#475569;margin:0 0 16px}"
            "a{color:#2563EB;text-decoration:none}a:hover{text-decoration:underline}"
            "</style></head><body><div class=\"card\">"
            "<h1>400 参数不合法</h1>"
            "<p>活动标识格式不正确。</p>"
            "<p><a href=\"/leader/activities\">返回活动管理</a></p>"
            "</div></body></html>"
        ).encode("utf-8")
        return 400, _html_headers(), body
    except db.BusyError:
        body = (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>系统繁忙</title>"
            "<style>body{font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;"
            "background:#F8FAFC;color:#0F172A;margin:0;padding:48px 16px;line-height:1.6}"
            ".card{max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;"
            "border-radius:10px;padding:24px}"
            "h1{font-size:1.25rem;margin:0 0 12px}"
            "p{color:#475569;margin:0 0 16px}"
            "a{color:#2563EB;text-decoration:none}a:hover{text-decoration:underline}"
            "</style></head><body><div class=\"card\">"
            "<h1>503 系统繁忙</h1>"
            "<p>系统繁忙，请稍后重试。</p>"
            "<p><a href=\"/leader/activities\">返回活动管理</a></p>"
            "</div></body></html>"
        ).encode("utf-8")
        return 503, _html_headers(), body

    activity = data.get("activity") or {}
    items = data.get("items") or []
    print_time = _format_print_time()
    body_bytes = _render_print_page(activity, items, keyword or "", print_time)
    return 200, _html_headers(), body_bytes


# ---------------------------------------------------------------------------
# API 路由匹配与分发
# ---------------------------------------------------------------------------

def match_api(method: str, path: str) -> Optional[str]:
    """返回命中的 API 名称；未命中返回 None。path 可含查询串。"""
    pure = _pure_path(path)
    if method == "GET" and _API_ROSTER_RE.match(pure):
        return "get_roster"
    return None


def dispatch_api(
    method: str,
    path: str,
    raw_body: bytes,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> Optional[RouterResult]:
    """分发名单相关 JSON API。未命中返回 None，由 app.py 继续分发。"""
    pure = _pure_path(path)
    if method != "GET":
        return None
    match = _API_ROSTER_RE.match(pure)
    if not match:
        return None
    activity_id = match.group(1)
    query = _extract_query(path)
    return handle_get_roster(activity_id, query, cookie_header, db_path)


# ---------------------------------------------------------------------------
# 页面路由：打印页
# ---------------------------------------------------------------------------

def dispatch_page(
    path: str,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> Optional[RouterResult]:
    """分发名单打印页路由。未命中返回 None。"""
    pure = _pure_path(path)
    match = _PRINT_ROUTE_RE.match(pure)
    if not match:
        return None
    activity_id = match.group(1)
    query = _extract_query(path)
    return handle_print_page(activity_id, query, cookie_header, db_path)

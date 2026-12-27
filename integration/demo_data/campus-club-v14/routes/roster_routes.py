"""名单路由：GET /api/activities/{id}/registrations 与打印页 /activities/{id}/roster/print。

约定：
- handle(method, full_path, headers, raw_body) 统一返回 (status, headers, body) 三元组或 None；
- 本模块只处理 GET；未命中或方法不匹配返回 None，交由汇总分发器统一判定 404/405；
- 打印页未登录返回 302 跳转 /login（与页面路由约定一致）。
"""

from __future__ import annotations

import html
import re
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

from services.roster_service import build_print_view, list_roster
from validation import ApiError, ApiError as _ApiError  # 显式复用统一错误对象
from validation import (
    ERROR_UNAUTHENTICATED,
    error_response,
    json_response,
    ok_payload,
)

Response = tuple[int, list[tuple[str, str]], bytes]

# /api/activities/{id}/registrations —— 仅数字 id 命中，避免吞掉兄弟静态路由。
_REGISTRATIONS_RE = re.compile(r"^/api/activities/(\d+)/registrations$")
# /activities/{id}/roster/print
_PRINT_RE = re.compile(r"^/activities/(\d+)/roster/print$")


# ---------------------------------------------------------------------------
# 辅助函数：纯函数，便于测试直接调用
# ---------------------------------------------------------------------------
def _strip_query(path: str) -> str:
    """剥离查询串，仅用于路径正则匹配。"""
    if not isinstance(path, str):
        return ""
    return path.split("?", 1)[0]


def _query_value(full_path: str, name: str) -> str:
    """从原始 full_path 中读取查询参数（保留其余参数，不做 strip）。"""
    if not isinstance(full_path, str) or "?" not in full_path:
        return ""
    query = urlsplit(full_path).query
    values = parse_qs(query, keep_blank_values=True).get(name, [""])
    return values[0] if values else ""


def _escape(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


# ---------------------------------------------------------------------------
# JSON 接口：GET /api/activities/{id}/registrations?q=
# ---------------------------------------------------------------------------
def _handle_roster_api(
    full_path: str, headers: object, activity_id: int
) -> Response:
    q = _query_value(full_path, "q")
    try:
        data = list_roster(headers, activity_id, q)
    except ApiError as err:
        return error_response(err)
    return json_response(200, ok_payload(data))


# ---------------------------------------------------------------------------
# 打印页：GET /activities/{id}/roster/print?q=
# ---------------------------------------------------------------------------
def _redirect_to_login(headers: list[tuple[str, str]]) -> Response:
    body = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>请先登录</title></head><body><p>请先登录后查看报名名单。</p>"
        "<p><a href=\"/login\">前往登录</a></p></body></html>"
    ).encode("utf-8")
    return (302, headers, body)


def _error_page(status: int, app_err: ApiError) -> Response:
    """打印页的只读错误页（不渲染任何名单数据）。"""
    title = "无权访问" if status == 403 else ("页面不存在" if status == 404 else "请求失败")
    message = _escape(app_err.message or title)
    page = (
        "<!DOCTYPE html>"
        "<html lang=\"zh-CN\">"
        "<head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{_escape(title)}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;margin:48px auto;"
        "max-width:640px;padding:0 16px;color:#1f2937;background:#F8FAFC;}"
        "h1{font-size:20px;margin:0 0 12px;}"
        "p{color:#475569;line-height:1.6;}"
        ".box{background:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;padding:24px;}"
        "a{color:#2563EB;}"
        "</style>"
        "</head>"
        "<body>"
        "<div class=\"box\">"
        f"<h1>{_escape(title)}</h1>"
        f"<p>{message}</p>"
        "<p><a href=\"/login\">前往登录</a></p>"
        "</div>"
        "</body>"
        "</html>"
    ).encode("utf-8")
    return (
        int(status),
        [("Content-Type", "text/html; charset=utf-8")],
        page,
    )


def _render_print_page(data: dict[str, Any]) -> bytes:
    """服务端输出只读打印页：活动名称、当前名单、打印时间与空名单说明。"""
    activity = data.get("activity") or {}
    items = data.get("items") or []
    total = data.get("total", len(items))
    query = data.get("query") or ""
    printed_at = data.get("printed_at") or ""

    title = _escape(activity.get("title", ""))

    filter_note = (
        f"<p class=\"meta\">当前筛选关键词：<strong>{_escape(query)}</strong></p>"
        if query
        else ""
    )

    if items:
        rows = "".join(
            "<tr>"
            f"<td class=\"num\">{index}</td>"
            f"<td>{_escape(item.get('username', ''))}</td>"
            f"<td>{_escape(item.get('display_name', ''))}</td>"
            f"<td class=\"num\">{_escape(item.get('registered_at', ''))}</td>"
            "</tr>"
            for index, item in enumerate(items, start=1)
        )
        table_html = (
            "<table>"
            "<thead><tr>"
            "<th class=\"num\">序号</th>"
            "<th>学生账号</th>"
            "<th>显示姓名</th>"
            "<th class=\"num\">报名时间</th>"
            "</tr></thead>"
            f"<tbody>{rows}</tbody>"
            "</table>"
        )
    else:
        table_html = (
            "<p class=\"empty\">当前没有报名名单记录。</p>"
        )

    page = (
        "<!DOCTYPE html>"
        "<html lang=\"zh-CN\">"
        "<head>"
        "<meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>报名名单 - {title}</title>"
        "<style>"
        ":root{--bg-canvas:#F8FAFC;--bg-surface:#FFFFFF;--text-primary:#1F2937;"
        "--text-secondary:#475569;--border-subtle:#E2E8F0;--accent:#2563EB;"
        "--state-danger:#DC2626;}"
        "*{box-sizing:border-box;}"
        "body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;margin:0;"
        "padding:24px;background:var(--bg-canvas);color:var(--text-primary);"
        "font-size:14px;line-height:1.6;}"
        "main{max-width:880px;margin:0 auto;background:var(--bg-surface);"
        "border:1px solid var(--border-subtle);border-radius:10px;padding:24px;}"
        "h1{font-size:20px;margin:0 0 8px;}"
        ".meta{margin:4px 0;color:var(--text-secondary);}"
        ".meta strong{color:var(--text-primary);}"
        "table{width:100%;border-collapse:collapse;margin-top:16px;}"
        "th,td{border-bottom:1px solid var(--border-subtle);padding:8px 10px;"
        "text-align:left;vertical-align:top;}"
        "th{background:#F1F5F9;font-weight:600;}"
        ".num{font-variant-numeric:tabular-nums;}"
        ".empty{color:var(--state-danger);margin-top:16px;}"
        ".toolbar{margin-top:20px;}"
        "button{font:inherit;padding:8px 14px;border-radius:8px;cursor:pointer;"
        "border:1px solid var(--border-subtle);background:var(--bg-surface);"
        "color:var(--text-primary);}"
        "button:hover{background:#F1F5F9;}"
        "button:focus-visible{outline:2px solid var(--accent);outline-offset:2px;}"
        "@media print{"
        "body{background:#FFFFFF;padding:0;font-size:12pt;}"
        "main{border:none;border-radius:0;padding:0;max-width:none;}"
        ".toolbar{display:none;}"
        "th{background:transparent;}"
        "}"
        "@media (prefers-reduced-motion: reduce){*{animation:none;transition:none;}}"
        "</style>"
        "</head>"
        "<body>"
        "<main>"
        f"<h1>{title} · 报名名单</h1>"
        f"<p class=\"meta\">打印时间：<strong class=\"num\">{_escape(printed_at)}</strong></p>"
        f"<p class=\"meta\">当前名单人数：<strong class=\"num\">{int(total)}</strong></p>"
        f"{filter_note}"
        f"{table_html}"
        "<div class=\"toolbar\">"
        "<button type=\"button\" onclick=\"window.print()\">打印本页</button>"
        "</div>"
        "</main>"
        "</body>"
        "</html>"
    )
    return page.encode("utf-8")


def _handle_print_page(
    full_path: str, headers: object, activity_id: int
) -> Response:
    q = _query_value(full_path, "q")
    try:
        data = build_print_view(headers, activity_id, q)
    except ApiError as err:
        if err.status == 401:
            return _redirect_to_login(
                [("Location", "/login"), ("Content-Type", "text/html; charset=utf-8")]
            )
        return _error_page(err.status, err)

    # 仅对会话错误的处理之外，成功时输出打印页。
    return (
        200,
        [("Content-Type", "text/html; charset=utf-8")],
        _render_print_page(data),
    )


# ---------------------------------------------------------------------------
# 路由注册与分发
# ---------------------------------------------------------------------------
def register_routes() -> list[str]:
    """返回本模块负责的路由描述，供汇总模块登记。"""
    return [
        "GET /api/activities/{id}/registrations",
        "GET /activities/{id}/roster/print",
    ]


def handle(
    method: str, full_path: str, headers: object, raw_body: bytes = b""
) -> Optional[Response]:
    """按方法与路径匹配处理请求；未命中返回 None，交由汇总分发器继续。

    full_path 必须保留查询串，以便读取 ?q= 关键词。
    """
    if not isinstance(full_path, str):
        return None
    pure_path = _strip_query(full_path)

    match = _REGISTRATIONS_RE.match(pure_path)
    if match:
        # 本模块仅声明 GET；其它方法不在此处 405，交汇总分发器判定。
        if method.upper() != "GET":
            return None
        return _handle_roster_api(full_path, headers, int(match.group(1)))

    print_match = _PRINT_RE.match(pure_path)
    if print_match:
        if method.upper() != "GET":
            return None
        return _handle_print_page(full_path, headers, int(print_match.group(1)))

    return None


# 兼容不同汇总层的命名约定，指向同一个实现。
dispatch = handle
handle_request = handle


__all__ = [
    "handle",
    "dispatch",
    "handle_request",
    "register_routes",
    "_strip_query",
    "_query_value",
    "_render_print_page",
    "ERROR_UNAUTHENTICATED",
]

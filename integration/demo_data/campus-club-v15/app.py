"""应用入口：数据库初始化、静态资源路由、页面与 API 总分发、HTTP 服务启动。

分发顺序（防止动态参数路由抢先吞掉兄弟静态路由）：
1. 静态资源 /static/<文件名>
2. API 路由：依次询问 routes_auth / routes_activities / routes_student /
   routes_roster / routes_admin，各子模块未命中即返回 None 并继续；
   全部未命中时统一返回 404（路径不存在）或 405（路径存在但方法不匹配）。
3. 页面路由：/、/login、/activities、/leader/*、/admin/*、/activities/{id}/roster/print。

所有子模块统一返回 (status, headers, body) 三元组，headers 为 [(name, value), ...]。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import db
import pages
import routes_activities
import routes_admin
import routes_auth
import routes_roster
import routes_student

RouterResult = tuple[int, list[tuple[str, str]], bytes]

BASE_DIR: Path = Path(__file__).resolve().parent
STATIC_DIR: Path = BASE_DIR / "static"

DEFAULT_HOST: str = "0.0.0.0"
DEFAULT_PORT: int = 8000

# 子路由模块按注册顺序排列：静态精确路径优先，动态参数路由靠后。
API_MODULES: tuple[Any, ...] = (
    routes_auth,
    routes_student,
    routes_activities,
    routes_roster,
    routes_admin,
)

# 页面路由分发顺序：具体页面优先，通配前缀靠后。
PAGE_MODULES: tuple[Any, ...] = (
    pages,
    routes_student,
    routes_activities,
    routes_roster,
    routes_admin,
)

_STATIC_RE = re.compile(r"^/static/([A-Za-z0-9_.\-]+)$")

STATIC_CONTENT_TYPES: dict[str, str] = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
    ".png": "image/png",
}

# 用于 404/405 判定的已知 API 路径集合（不含查询串）。
_KNOWN_API_PATHS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/api/register$"),
    re.compile(r"^/api/login$"),
    re.compile(r"^/api/logout$"),
    re.compile(r"^/api/me$"),
    re.compile(r"^/api/me/registrations$"),
    re.compile(r"^/api/activities$"),
    re.compile(r"^/api/activities/mine$"),
    re.compile(r"^/api/activities/published$"),
    re.compile(r"^/api/activities/\d+$"),
    re.compile(r"^/api/activities/\d+/publish$"),
    re.compile(r"^/api/activities/\d+/registrations$"),
    re.compile(r"^/api/admin/activities$"),
    re.compile(r"^/api/admin/activities/\d+$"),
)

_KNOWN_PAGE_PATHS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/$"),
    re.compile(r"^/login$"),
    re.compile(r"^/activities$"),
    re.compile(r"^/leader/activities$"),
    re.compile(r"^/leader/activities/\d+/roster$"),
    re.compile(r"^/activities/\d+/roster/print$"),
    re.compile(r"^/admin/login$"),
    re.compile(r"^/admin/activities$"),
    re.compile(r"^/admin/activities/\d+$"),
    re.compile(r"^/admin$"),
)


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


def _json_error(status: int, code: str, message: str) -> RouterResult:
    payload = {"ok": False, "error": {"code": code, "message": message}}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, _json_headers(), body


def _not_found() -> RouterResult:
    return _json_error(404, "404 NOT_FOUND", "请求的资源不存在")


def _method_not_allowed() -> RouterResult:
    return _json_error(405, "405 METHOD_NOT_ALLOWED", "请求方法不被允许")


def _internal_error() -> RouterResult:
    return _json_error(500, "500 INTERNAL_ERROR", "服务器内部错误")


# ---------------------------------------------------------------------------
# 静态资源
# ---------------------------------------------------------------------------


def serve_static(pure_path: str) -> Optional[RouterResult]:
    """处理 /static/<文件名>；不存在或非法文件名返回 None，交由后续逻辑。"""
    match = _STATIC_RE.match(pure_path)
    if not match:
        return None
    name = match.group(1)
    if name in (".", "..") or ".." in name or "/" in name or "\\" in name:
        return None
    target = (STATIC_DIR / name).resolve()
    try:
        target.relative_to(STATIC_DIR.resolve())
    except ValueError:
        return None
    if not target.is_file():
        return None
    try:
        body = target.read_bytes()
    except OSError:
        return None
    content_type = STATIC_CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
    headers: list[tuple[str, str]] = [
        ("Content-Type", content_type),
        ("Cache-Control", "no-cache"),
    ]
    return 200, headers, body


# ---------------------------------------------------------------------------
# API 分发
# ---------------------------------------------------------------------------


def is_known_path(pure_path: str) -> bool:
    for pattern in _KNOWN_API_PATHS:
        if pattern.match(pure_path):
            return True
    for pattern in _KNOWN_PAGE_PATHS:
        if pattern.match(pure_path):
            return True
    return False


# 兼容页面路由不带查询串匹配，但转发给子模块时保留 full_path。
def dispatch_api(
    method: str,
    full_path: str,
    raw_body: bytes,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> Optional[RouterResult]:
    for module in API_MODULES:
        dispatch = getattr(module, "dispatch_api", None)
        if dispatch is None:
            continue
        try:
            result = dispatch(method, full_path, raw_body, cookie_header, db_path)
        except db.BusyError:
            return _json_error(503, "503 BUSY", "系统繁忙，请稍后重试")
        except Exception:
            _log_exception("API")
            return _internal_error()
        if result is not None:
            return result
    return None


# ---------------------------------------------------------------------------
# 页面分发
# ---------------------------------------------------------------------------


def dispatch_page(
    full_path: str,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> Optional[RouterResult]:
    pure_path = full_path.split("?", 1)[0]
    if pure_path == "/" or pure_path == "":
        try:
            return pages.page_index(cookie_header, db_path)
        except db.BusyError:
            return _json_error(503, "503 BUSY", "系统繁忙，请稍后重试")
        except Exception:
            _log_exception("PAGE /")
            return pages._server_error_page()
    if pure_path == "/login":
        try:
            return routes_auth.handle_login_page(cookie_header, db_path)
        except db.BusyError:
            return _json_error(503, "503 BUSY", "系统繁忙，请稍后重试")
        except Exception:
            _log_exception("PAGE /login")
            return pages._server_error_page()
    for module in PAGE_MODULES:
        dispatch = getattr(module, "dispatch_page", None)
        if dispatch is None:
            continue
        try:
            result = dispatch(full_path, cookie_header, db_path)
        except db.BusyError:
            return _json_error(503, "503 BUSY", "系统繁忙，请稍后重试")
        except Exception:
            _log_exception("PAGE " + pure_path)
            return pages._server_error_page()
        if result is not None:
            return result
    return None


# ---------------------------------------------------------------------------
# 请求处理
# ---------------------------------------------------------------------------


def _log_exception(prefix: str) -> None:
    """记录未预期异常的摘要，不输出堆栈、密码、会话标识或名单。"""
    try:
        exc_type, exc, _tb = sys.exc_info()
        name = exc_type.__name__ if exc_type else "Exception"
        msg = str(exc)[:200] if exc else ""
        sys.stderr.write(f"[{prefix}] unexpected {name}: {msg}\n")
        sys.stderr.flush()
    except Exception:
        pass


def handle_request(
    method: str,
    full_path: str,
    raw_body: bytes,
    cookie_header: Optional[str],
    db_path: Optional[str],
) -> RouterResult:
    """纯分发函数：返回最终响应三元组。便于单元测试直接调用。"""
    if not isinstance(full_path, str) or not full_path:
        return _not_found()
    pure_path = full_path.split("?", 1)[0]

    if method == "GET":
        static = serve_static(pure_path)
        if static is not None:
            return static

    if pure_path.startswith("/api/"):
        result = dispatch_api(method, full_path, raw_body, cookie_header, db_path)
        if result is not None:
            return result
        if is_known_path(pure_path):
            return _method_not_allowed()
        return _not_found()

    if method == "GET":
        result = dispatch_page(full_path, cookie_header, db_path)
        if result is not None:
            return result
        if is_known_path(pure_path):
            return _method_not_allowed()
        return _not_found()

    # 页面路径只支持 GET；已知页面路径的其它方法返回 405。
    if is_known_path(pure_path):
        return _method_not_allowed()
    return _not_found()


class AppRequestHandler(BaseHTTPRequestHandler):
    server_version = "CampusClubActivity/1.0"
    protocol_version = "HTTP/1.0"

    # 统一从环境读取数据库路径，避免多进程/多线程重复解析。
    def _db_path(self) -> Optional[str]:
        return os.environ.get("DB_PATH") or None

    def _read_body(self) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return b""
        try:
            length = int(raw_len)
        except (TypeError, ValueError):
            return b""
        if length <= 0:
            return b""
        # 限制请求体大小，避免内存滥用。
        max_len = 1024 * 1024
        if length > max_len:
            length = max_len
        return self.rfile.read(length)

    def _send(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        # 剥离上游重复的 Content-Length 后统一发送一次。
        filtered: list[tuple[str, str]] = [
            (name, value)
            for name, value in (headers or [])
            if name.lower() not in ("content-length", "connection", "transfer-encoding")
        ]
        body = body if isinstance(body, (bytes, bytearray)) else b""
        # 剥离后按 send_header 逐条发送，便于 CORS 等自定义头保留。
        try:
            self.send_response(status)
            for name, value in filtered:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle(self, method: str) -> None:
        try:
            raw_body = self._read_body() if method in ("POST", "PUT", "PATCH") else b""
            result = handle_request(
                method=method,
                full_path=self.path or "/",
                raw_body=raw_body,
                cookie_header=self.headers.get("Cookie"),
                db_path=self._db_path(),
            )
        except Exception:
            _log_exception(method + " " + (self.path or ""))
            result = _internal_error()
        status, headers, body = result
        self._send(status, headers, body)

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._handle("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle("DELETE")

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle("HEAD")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Allow", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # 只记录方法、路径、状态码与耗时摘要，不记录 Cookie 与请求体。
        try:
            sys.stderr.write("[HTTP] %s\n" % (format % args))
            sys.stderr.flush()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 服务启动
# ---------------------------------------------------------------------------


def _resolve_host() -> str:
    return os.environ.get("HOST") or DEFAULT_HOST


def _resolve_port() -> int:
    raw = os.environ.get("PORT")
    if not raw:
        return DEFAULT_PORT
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_PORT


def create_server(host: Optional[str] = None, port: Optional[int] = None) -> ThreadingHTTPServer:
    h = host if host is not None else _resolve_host()
    p = port if port is not None else _resolve_port()
    server = ThreadingHTTPServer((h, p), AppRequestHandler)
    server.daemon_threads = True
    return server


def main() -> int:
    db_path = db.ensure_initialized()
    host = _resolve_host()
    port = _resolve_port()
    try:
        server = create_server(host, port)
    except OSError as exc:
        sys.stderr.write(f"无法启动 HTTP 服务（{host}:{port}）：{exc}\n")
        sys.stderr.flush()
        return 1
    sys.stderr.write(
        f"校园社团活动管理平台已启动：http://{host}:{port} ，数据库：{db_path}\n"
    )
    sys.stderr.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

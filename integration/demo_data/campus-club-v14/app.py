"""应用入口：读取 HOST/PORT/DB_PATH，初始化数据库，挂载静态资源路由、页面与 API 路由，
启动 http.server 并实现统一异常处理。

职责：
- 从环境变量 HOST、PORT、DB_PATH 取得监听地址、端口与数据库位置（缺省 0.0.0.0:8000）。
- 启动前调用 db.init_db() 幂等初始化数据库结构。
- /static/* 映射到项目 static/ 目录（带路径穿越防护与 Content-Type 推断）。
- 其余请求统一交给 routes.handle(method, full_path, headers, raw_body)。
- 统一响应契约：(status, headers, body)，headers 为 [(name, value), ...]。
  剥离上游重复的 Content-Length，并始终补写准确的 Content-Length。
- 未预期异常返回 500 JSON envelope，不泄漏堆栈与内部路径。

启动说明见 README（本文件不重复书写启动命令）。
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import db
import routes
from validation import ApiError, ERROR_INTERNAL, error_response

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = (BASE_DIR / "static").resolve()

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8000

Response = tuple[int, list[tuple[str, str]], bytes]


# ---------------------------------------------------------------------------
# 配置解析
# ---------------------------------------------------------------------------
def resolve_host() -> str:
    raw = os.environ.get("HOST", "").strip()
    return raw or DEFAULT_HOST


def resolve_port() -> int:
    raw = os.environ.get("PORT", "").strip()
    if raw:
        try:
            value = int(raw)
            if 0 <= value <= 65535:
                return value
        except ValueError:
            pass
    return DEFAULT_PORT


# ---------------------------------------------------------------------------
# 静态资源
# ---------------------------------------------------------------------------
def _guess_content_type(path: Path) -> str:
    guessed, _encoding = mimetypes.guess_type(str(path))
    if not guessed:
        guessed = "application/octet-stream"
    if guessed.startswith("text/") or guessed in (
        "application/javascript",
        "application/json",
        "image/svg+xml",
    ):
        return f"{guessed}; charset=utf-8"
    return guessed


def serve_static(full_path: str) -> Response | None:
    """处理 /static/* 请求；非静态路径返回 None。

    仅允许读取 STATIC_DIR 内的常规文件，拒绝 `..` 路径穿越。
    """
    pure_path = (full_path or "").split("?", 1)[0]
    if not pure_path.startswith("/static/"):
        return None

    relative = unquote(pure_path[len("/static/"):])
    if not relative or relative.endswith("/"):
        return _not_found_static()

    candidate = (STATIC_DIR / relative).resolve()
    try:
        candidate.relative_to(STATIC_DIR)
    except ValueError:
        return _not_found_static()

    if not candidate.is_file():
        return _not_found_static()

    try:
        body = candidate.read_bytes()
    except OSError:
        return _not_found_static()

    headers = [
        ("Content-Type", _guess_content_type(candidate)),
        ("Cache-Control", "no-cache"),
    ]
    return 200, headers, body


def _not_found_static() -> Response:
    body = json.dumps(
        {"ok": False, "error": {"code": "404 NOT_FOUND", "message": "静态资源不存在"}},
        ensure_ascii=False,
    ).encode("utf-8")
    return 404, [("Content-Type", "application/json; charset=utf-8")], body


# ---------------------------------------------------------------------------
# 分发
# ---------------------------------------------------------------------------
def dispatch_request(method: str, full_path: str, headers: Any, raw_body: bytes) -> Response:
    """静态资源 → API/页面路由；任一环节抛错由调用方统一转 500。"""
    static_response = serve_static(full_path)
    if static_response is not None:
        return static_response

    return routes.handle(method, full_path, headers, raw_body)


# ---------------------------------------------------------------------------
# HTTP Handler
# ---------------------------------------------------------------------------
class AppRequestHandler(BaseHTTPRequestHandler):
    """统一处理入口：严格按 (status, headers, body) 契约输出响应。"""

    server_version = "CampusClub/1.0"
    protocol_version = "HTTP/1.1"

    # 关闭默认访问日志，改为精简日志（不记录会话标识与请求体）。
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        # 防御超大请求体：上限 1MB。
        if length > 1024 * 1024:
            length = 1024 * 1024
        return self.rfile.read(length)

    def _collect_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        for name, value in self.headers.items():
            key = name.lower()
            if key in headers:
                headers[key] = f"{headers[key]}, {value}"
            else:
                headers[key] = value
        return headers

    def _handle(self, method: str) -> None:
        try:
            raw_body = self._read_body()
            headers = self._collect_headers()
            status, out_headers, body = dispatch_request(
                method, self.path, headers, raw_body
            )
        except ApiError as err:
            status, out_headers, body = error_response(err)
        except Exception:  # noqa: BLE001 - 统一兜底，避免直接断开连接
            traceback.print_exc(file=sys.stderr)
            err = ApiError(500, "服务器内部错误，请稍后重试", code=ERROR_INTERNAL)
            status, out_headers, body = error_response(err)

        self._send_contract_response(status, out_headers, body, head_only=(method == "HEAD"))

        try:
            sys.stderr.write(
                f"{self.address_string()} {method} {self.path.split('?', 1)[0]} -> {status}\n"
            )
        except Exception:  # noqa: BLE001
            pass

    def _send_contract_response(
        self,
        status: int,
        out_headers: list[tuple[str, str]],
        body: bytes,
        head_only: bool = False,
    ) -> None:
        if body is None:
            body = b""
        if not isinstance(body, (bytes, bytearray)):
            body = str(body).encode("utf-8")
        payload = bytes(body)

        self.send_response(int(status))

        # 剥离上游可能重复的 Content-Length / Transfer-Encoding，统一补写一次。
        for name, value in (out_headers or []):
            lower = (name or "").lower()
            if lower in ("content-length", "transfer-encoding", "connection"):
                continue
            self.send_header(name, str(value))

        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()

        if head_only:
            return
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # HTTP 方法入口 -------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._handle("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle("DELETE")

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle("PATCH")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._handle("OPTIONS")


class AppServer(ThreadingHTTPServer):
    """允许端口复用，关闭时不留半开连接。"""

    daemon_threads = True
    allow_reuse_address = True


def create_server(host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    """创建服务器实例，供 __main__ 与测试复用。"""
    bind_host = host if host is not None else resolve_host()
    bind_port = port if port is not None else resolve_port()
    return AppServer((bind_host, bind_port), AppRequestHandler)


def main() -> int:
    db_path = db.init_db()
    host = resolve_host()
    port = resolve_port()

    server = create_server(host, port)
    actual_host, actual_port = server.server_address[0], server.server_address[1]
    sys.stderr.write(f"SQLite: {db_path}\n")
    sys.stderr.write(f"Serving on http://{actual_host}:{actual_port}\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\nStopping server...\n")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

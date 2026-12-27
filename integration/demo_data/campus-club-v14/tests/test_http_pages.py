"""HTTP 页面与接口冒烟测试：启动本地服务、页面 HTML 内容、登录 Cookie、核心 API 断言。

本文件使用 unittest.TestCase，可被 unittest 自动发现；不依赖外部服务，
使用临时 SQLite 文件与动态端口启动 app.py 子进程，测试结束清理进程与临时目录。

说明：页面渲染、登录 Cookie 与核心写路径的端到端行为由 tests/test_acceptance_e2e.py
覆盖；本文件补充静态资源、页面 HTML 骨架、统一错误 envelope、静态路由与 404/405
分发、注销后会话失效及管理员只读边界等冒烟断言。
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
APP_ENTRY = BASE_DIR / "app.py"
DEFAULT_PASSWORD = "SmokePass123"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _extract_cookie_pair(set_cookie: Optional[str]) -> Optional[str]:
    if not set_cookie:
        return None
    first = set_cookie.split(";", 1)[0].strip()
    if not first:
        return None
    if first.replace(" ", "") == "session_id=":
        return None
    return first


class _HttpResponse:
    def __init__(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def header(self, name: str) -> Optional[str]:
        target = name.lower()
        for key, value in self.headers:
            if key.lower() == target:
                return value
        return None


class HttpSmokeTest(unittest.TestCase):
    """启动真实 HTTP 服务，验证静态资源、页面 HTML 与 API 契约。"""

    server_proc: Optional[subprocess.Popen] = None
    port: int = 0
    temp_dir: Optional[tempfile.TemporaryDirectory] = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory(prefix="campus_club_smoke_")
        db_path = Path(cls.temp_dir.name) / "smoke.db"
        cls.port = _find_free_port()

        env = os.environ.copy()
        env["HOST"] = "127.0.0.1"
        env["PORT"] = str(cls.port)
        env["DB_PATH"] = str(db_path)

        # 不设置未消费的 stdout/stderr=PIPE，避免 Windows 管道缓冲写满导致死锁。
        cls.server_proc = subprocess.Popen(
            [sys.executable, str(APP_ENTRY)],
            cwd=str(BASE_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if not cls._wait_until_ready(timeout=20.0):
            cls._terminate_server()
            raise RuntimeError("HTTP 服务在超时时间内未就绪")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._terminate_server()
        if cls.temp_dir is not None:
            cls.temp_dir.cleanup()
            cls.temp_dir = None

    @classmethod
    def _terminate_server(cls) -> None:
        proc = cls.server_proc
        cls.server_proc = None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)

    @classmethod
    def _wait_until_ready(cls, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cls.server_proc is not None and cls.server_proc.poll() is not None:
                return False
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=0.5):
                    return True
            except OSError:
                time.sleep(0.1)
        return False

    # ------------------------------------------------------------------
    # 请求辅助
    # ------------------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        cookie: Optional[str] = None,
    ) -> _HttpResponse:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        headers: dict[str, str] = {}
        payload: Optional[bytes] = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if cookie:
            headers["Cookie"] = cookie
        try:
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return _HttpResponse(resp.status, resp.getheaders(), raw)
        finally:
            conn.close()

    def request_no_redirect(
        self,
        method: str,
        path: str,
        cookie: Optional[str] = None,
    ) -> _HttpResponse:
        return self.request(method, path, body=None, cookie=cookie)

    def register_user(
        self,
        username: str,
        role: str,
        display_name: str,
        password: str = DEFAULT_PASSWORD,
    ) -> _HttpResponse:
        return self.request(
            "POST",
            "/api/register",
            body={
                "username": username,
                "password": password,
                "role": role,
                "display_name": display_name,
            },
        )

    def login_user(self, username: str, password: str = DEFAULT_PASSWORD) -> tuple[_HttpResponse, Optional[str]]:
        resp = self.request(
            "POST", "/api/login", body={"username": username, "password": password}
        )
        cookie = _extract_cookie_pair(resp.header("Set-Cookie"))
        return resp, cookie

    # ------------------------------------------------------------------
    # 静态资源与页面骨架
    # ------------------------------------------------------------------
    def test_index_page_contains_role_and_admin_entries(self) -> None:
        resp = self.request("GET", "/")
        self.assertEqual(resp.status, 200)
        text = resp.text
        self.assertIn("<!doctype html>", text.lower())
        for marker in ("link-login", "link-activities", "link-leader", "link-admin"):
            self.assertIn(marker, text, f"首页缺少入口元素 {marker}")

    def test_static_stylesheet_is_served(self) -> None:
        resp = self.request("GET", "/static/styles.css")
        self.assertEqual(resp.status, 200)
        content_type = resp.header("Content-Type") or ""
        self.assertIn("text/css", content_type)
        self.assertIn("--accent", resp.text)

    def test_static_path_traversal_rejected(self) -> None:
        resp = self.request("GET", "/static/../app.py")
        self.assertIn(resp.status, (400, 403, 404))

    def test_login_page_contains_forms(self) -> None:
        resp = self.request("GET", "/login")
        self.assertEqual(resp.status, 200)
        text = resp.text
        self.assertIn("login-form", text)
        self.assertIn("register-form", text)
        self.assertIn("login-username", text)
        self.assertIn("register-role", text)

    def test_protected_page_redirects_unauthenticated(self) -> None:
        resp = self.request_no_redirect("GET", "/leader/activities")
        self.assertEqual(resp.status, 302)
        location = resp.header("Location") or ""
        self.assertIn("/login", location)

    # ------------------------------------------------------------------
    # 错误 envelope 与分发
    # ------------------------------------------------------------------
    def test_unknown_api_route_returns_404_envelope(self) -> None:
        resp = self.request("GET", "/api/not-exists")
        self.assertEqual(resp.status, 404)
        payload = resp.json()
        self.assertFalse(payload["ok"])
        self.assertIn("404", payload["error"]["code"])

    def test_wrong_method_returns_405_envelope(self) -> None:
        resp = self.request("DELETE", "/api/login")
        self.assertIn(resp.status, (404, 405))
        payload = resp.json()
        self.assertFalse(payload["ok"])
        self.assertIn("error", payload)

    def test_me_requires_authentication(self) -> None:
        resp = self.request("GET", "/api/me")
        self.assertEqual(resp.status, 401)
        payload = resp.json()
        self.assertFalse(payload["ok"])
        self.assertIn("401", payload["error"]["code"])

    def test_malformed_json_body_returns_400(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(
                "POST",
                "/api/login",
                body=b"{not-json",
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
        finally:
            conn.close()
        self.assertEqual(status, 400)
        payload = json.loads(raw.decode("utf-8"))
        self.assertFalse(payload["ok"])

    def test_response_contains_content_length(self) -> None:
        resp = self.request("GET", "/api/me")
        length_header = resp.header("Content-Length")
        self.assertIsNotNone(length_header)
        self.assertEqual(int(length_header or "-1"), len(resp.body))

    # ------------------------------------------------------------------
    # 注册 / 登录 / 会话 Cookie
    # ------------------------------------------------------------------
    def test_register_login_and_session_cookie(self) -> None:
        username = "smoke_student"
        reg = self.register_user(username, "student", "冒烟学生")
        self.assertEqual(reg.status, 201)
        payload = reg.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["role"], "student")
        self.assertNotIn("password", json.dumps(payload))

        login_resp, cookie = self.login_user(username)
        self.assertEqual(login_resp.status, 200)
        self.assertIsNotNone(cookie, "登录响应缺少 session_id Cookie")
        self.assertIn("session_id=", cookie or "")
        set_cookie = (login_resp.header("Set-Cookie") or "").lower()
        self.assertIn("httponly", set_cookie)
        self.assertIn("samesite=lax", set_cookie)

        me = self.request("GET", "/api/me", cookie=cookie)
        self.assertEqual(me.status, 200)
        me_payload = me.json()
        self.assertTrue(me_payload["ok"])
        self.assertEqual(me_payload["data"]["username"], username)

    def test_duplicate_username_returns_conflict(self) -> None:
        username = "smoke_dup"
        first = self.register_user(username, "student", "重复用户")
        self.assertEqual(first.status, 201)
        second = self.register_user(username, "student", "重复用户")
        self.assertEqual(second.status, 409)
        self.assertFalse(second.json()["ok"])

    def test_login_with_wrong_password_returns_401_without_cookie(self) -> None:
        resp = self.request(
            "POST", "/api/login", body={"username": "smoke_missing_user", "password": "nope"}
        )
        self.assertEqual(resp.status, 401)
        self.assertIsNone(resp.header("Set-Cookie"))

    def test_logout_invalidates_session(self) -> None:
        username = "smoke_logout"
        self.register_user(username, "student", "注销用户")
        _login_resp, cookie = self.login_user(username)
        self.assertIsNotNone(cookie)

        out = self.request("POST", "/api/logout", cookie=cookie)
        self.assertEqual(out.status, 200)

        after = self.request("GET", "/api/me", cookie=cookie)
        self.assertEqual(after.status, 401)

    def test_register_validation_returns_422_with_fields(self) -> None:
        resp = self.request(
            "POST",
            "/api/register",
            body={"username": "", "password": "1", "role": "ghost", "display_name": ""},
        )
        self.assertEqual(resp.status, 422)
        payload = resp.json()
        self.assertFalse(payload["ok"])
        fields = payload["error"].get("fields") or {}
        self.assertTrue(fields, "422 响应必须包含字段级错误")

    # ------------------------------------------------------------------
    # 管理员只读边界（冒烟）
    # ------------------------------------------------------------------
    def test_admin_cannot_create_activity(self) -> None:
        username = "smoke_admin"
        reg = self.register_user(username, "admin", "冒烟管理员")
        self.assertEqual(reg.status, 201)
        _login_resp, cookie = self.login_user(username)
        self.assertIsNotNone(cookie)

        resp = self.request(
            "POST",
            "/api/activities",
            body={
                "title": "越权活动",
                "starts_at": "2026-06-01T09:00:00",
                "location": "操场",
                "description": "不应创建",
            },
            cookie=cookie,
        )
        self.assertEqual(resp.status, 403)
        self.assertFalse(resp.json()["ok"])

    def test_admin_summary_requires_admin_role(self) -> None:
        resp = self.request("GET", "/api/admin/activities")
        self.assertEqual(resp.status, 401)

        username = "smoke_student_forbidden"
        self.register_user(username, "student", "普通学生")
        _login_resp, cookie = self.login_user(username)
        self.assertIsNotNone(cookie)

        forbidden = self.request("GET", "/api/admin/activities", cookie=cookie)
        self.assertEqual(forbidden.status, 403)


if __name__ == "__main__":
    unittest.main()

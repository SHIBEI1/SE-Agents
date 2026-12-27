"""端到端验收测试：八项 Must 需求主流程、打印视图内容与数据快照一致性。

每个用例类在 setUpClass 中以临时数据库、空闲端口和子进程方式独立启动服务，
结束后终止并回收子进程，保证测试顺序无关且不依赖外部已启动服务。
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin1234")
LEADER_PASSWORD = "pass1234"
STUDENT_PASSWORD = "pass1234"
PRINT_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """禁止自动跟随重定向，便于断言跳转目标。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _snapshot(db_path: str) -> dict[str, object]:
    """读取核心表行数与内容哈希，用于断言拒绝请求前后数据不变。"""
    conn = sqlite3.connect(db_path)
    try:
        result: dict[str, object] = {}
        for table in ("users", "activities", "registrations"):
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            blob = json.dumps(rows, ensure_ascii=False, default=str).encode("utf-8")
            result[table] = (len(rows), hash(blob))
        return result
    finally:
        conn.close()


class _ServerCase(unittest.TestCase):
    """启动真实 HTTP 服务的公共基类。"""

    db_path: str = ""
    proc: subprocess.Popen | None = None
    base: str = ""
    _tmpdir: tempfile.TemporaryDirectory | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="campus_e2e_")
        cls.db_path = str(Path(cls._tmpdir.name) / "test.db")
        port = _free_port()
        env = os.environ.copy()
        env["HOST"] = "127.0.0.1"
        env["PORT"] = str(port)
        env["DB_PATH"] = cls.db_path
        env["ADMIN_PASSWORD"] = ADMIN_PASSWORD
        cls.proc = subprocess.Popen(
            [sys.executable, "app.py"],
            cwd=str(BASE_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cls.base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 15
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise RuntimeError("服务进程提前退出")
            try:
                cls.request("GET", "/")
                break
            except Exception:
                time.sleep(0.1)
        else:
            cls.tearDownClass()
            raise RuntimeError("服务启动超时")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc is not None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=5)
        if cls._tmpdir is not None:
            cls._tmpdir.cleanup()

    @classmethod
    def request(
        cls,
        method: str,
        path: str,
        payload: dict | None = None,
        cookie: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        url = cls.base + urllib.parse.quote(path, safe="/?&=%:")
        data = None
        headers: dict[str, str] = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if cookie:
            headers["Cookie"] = cookie
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=10) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers.items()), exc.read()

    @classmethod
    def request_json(cls, method: str, path: str, payload: dict | None = None, cookie: str | None = None):
        status, headers, body = cls.request(method, path, payload, cookie)
        try:
            data = json.loads(body.decode("utf-8")) if body else {}
        except json.JSONDecodeError:
            data = {}
        return status, headers, data

    @classmethod
    def register(cls, username: str, role: str, display_name: str) -> int:
        status, _, data = cls.request_json(
            "POST", "/api/register",
            {"username": username, "password": "pass1234", "role": role, "display_name": display_name},
        )
        assert status == 201, f"注册失败 {status} {data}"
        return int(data["data"]["user_id"])

    @classmethod
    def login(cls, username: str, password: str = LEADER_PASSWORD) -> str:
        status, headers, data = cls.request_json(
            "POST", "/api/login", {"username": username, "password": password}
        )
        assert status == 200, f"登录失败 {status} {data}"
        raw = headers.get("Set-Cookie", "")
        return raw.split(";", 1)[0]

    @classmethod
    def create_published_activity(cls, cookie: str, title: str, starts_at: str = "2026-05-01T09:00") -> int:
        status, _, data = cls.request_json(
            "POST", "/api/activities",
            {"title": title, "starts_at": starts_at, "location": "体育馆", "description": "说明"},
            cookie,
        )
        assert status == 201, f"创建活动失败 {status} {data}"
        aid = int(data["data"]["id"])
        status, _, data = cls.request_json("POST", f"/api/activities/{aid}/publish", None, cookie)
        assert status == 200, f"发布失败 {status} {data}"
        return aid


class MustFlowTests(_ServerCase):
    """TC-001 ~ TC-006 主流程。"""

    def test_01_register_login_and_me(self) -> None:
        self.register("alice", "student", "爱丽丝")
        status, _, data = self.request_json("POST", "/api/login", {"username": "alice", "password": "not-the-password"})
        self.assertEqual(status, 401)
        self.assertFalse(data.get("ok"))
        status, _, data = self.request_json(
            "POST", "/api/register",
            {"username": "alice", "password": "pass1234", "role": "student", "display_name": "重复"},
        )
        self.assertEqual(status, 409)
        cookie = self.login("alice")
        status, _, data = self.request_json("GET", "/api/me", None, cookie)
        self.assertEqual(status, 200)
        self.assertEqual(data["data"]["role"], "student")
        self.assertNotIn("password", json.dumps(data))
        status, _, _ = self.request_json("POST", "/api/logout", None, cookie)
        self.assertEqual(status, 200)
        status, _, _ = self.request_json("GET", "/api/me", None, cookie)
        self.assertEqual(status, 401)

    def test_02_draft_edit_publish_and_field_errors(self) -> None:
        self.register("leader_a", "club_leader", "负责人A")
        cookie = self.login("leader_a")
        status, _, data = self.request_json(
            "POST", "/api/activities",
            {"title": "", "starts_at": "2026-05-01", "location": "", "description": "x"},
            cookie,
        )
        self.assertEqual(status, 422)
        fields = data["error"].get("fields", {})
        self.assertIn("title", fields)
        self.assertIn("starts_at", fields)
        aid = self.create_published_activity(cookie, "开放日")
        status, _, data = self.request_json(
            "GET", "/api/activities/mine", None, cookie
        )
        self.assertEqual(status, 200)
        self.assertTrue(any(int(a["id"]) == aid for a in data["data"]))

    def test_03_student_visibility_and_registration(self) -> None:
        self.register("s_bob", "student", "鲍勃")
        cookie = self.login("s_bob")
        aid = self._activity_by_leader("leader_b", "可见活动")
        status, _, data = self.request_json("GET", "/api/activities/published", None, cookie)
        self.assertEqual(status, 200)
        titles = [a["title"] for a in data["data"]]
        self.assertIn("可见活动", titles)
        status, _, data = self.request_json("POST", f"/api/activities/{aid}/registrations", None, cookie)
        self.assertEqual(status, 201)
        self.assertEqual(data["data"]["status"], "registered")
        snapshot = _snapshot(self.db_path)
        status, _, _ = self.request_json("POST", f"/api/activities/{aid}/registrations", None, cookie)
        self.assertEqual(status, 409)
        self.assertEqual(snapshot, _snapshot(self.db_path))
        status, _, _ = self.request_json("POST", f"/api/activities/{aid}/registrations", None, None)
        self.assertEqual(status, 401)

    def test_04_roster_filter_and_isolation(self) -> None:
        aid = self._activity_by_leader("leader_c", "名单活动", register_student=("s_carl", "卡尔"))
        cookie = self.login("leader_c")
        status, _, data = self.request_json("GET", f"/api/activities/{aid}/registrations?q=卡尔", None, cookie)
        self.assertEqual(status, 200)
        self.assertEqual(data["data"]["total"], 1)
        self.assertEqual(data["data"]["items"][0]["username"], "s_carl")
        status, _, data = self.request_json("GET", f"/api/activities/{aid}/registrations?q=不存在的词", None, cookie)
        self.assertEqual(status, 200)
        self.assertEqual(data["data"]["total"], 0)
        student_cookie = self.login("s_carl")
        status, _, _ = self.request_json("GET", f"/api/activities/{aid}/registrations", None, student_cookie)
        self.assertEqual(status, 403)
        status, _, _ = self.request_json("GET", f"/api/activities/{aid}/registrations", None, None)
        self.assertEqual(status, 401)

    def test_05_admin_readonly_summary(self) -> None:
        self.register("admin_e2e", "admin", "管理员")
        cookie = self.login("admin_e2e")
        status, _, data = self.request_json("GET", "/api/admin/activities", None, cookie)
        self.assertEqual(status, 200)
        self.assertTrue(isinstance(data["data"], list))
        status, _, data = self.request_json("GET", "/api/admin/activities", None, None)
        self.assertEqual(status, 401)
        snapshot = _snapshot(self.db_path)
        status, _, _ = self.request_json(
            "POST", "/api/activities",
            {"title": "x", "starts_at": "2026-05-01T09:00", "location": "y", "description": "z"},
            cookie,
        )
        self.assertEqual(status, 403)
        self.assertEqual(snapshot, _snapshot(self.db_path))

    def test_06_print_view_content_and_time(self) -> None:
        aid = self._activity_by_leader("leader_f", "打印活动", register_student=("s_frank", "弗兰克"))
        cookie = self.login("leader_f")
        before = time.localtime()
        status, _, body = self.request(f"GET", f"/activities/{aid}/roster/print?q=弗兰克", cookie=cookie)
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn("打印活动", html)
        self.assertIn("s_frank", html)
        match = PRINT_TIME_RE.search(html)
        self.assertIsNotNone(match, "打印视图缺少 YYYY-MM-DD HH:mm 打印时间")
        rendered = time.strptime(match.group(0), "%Y-%m-%d %H:%M")
        self.assertLessEqual(abs(time.mktime(rendered) - time.mktime(before)), 180)
        student_cookie = self.login("s_frank")
        status, _, _ = self.request("GET", f"/activities/{aid}/roster/print", cookie=student_cookie)
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", f"/activities/{aid}/roster/print")
        self.assertIn(status, (302, 401, 403))

    # ---- 辅助 -------------------------------------------------------------
    def _activity_by_leader(
        self, username: str, title: str, register_student: tuple[str, str] | None = None
    ) -> int:
        if register_student is not None and not self._user_exists(username):
            self.register(username, "club_leader", username)
        elif not self._user_exists(username):
            self.register(username, "club_leader", username)
        cookie = self.login(username)
        aid = self.create_published_activity(cookie, title)
        if register_student is not None:
            s_name, s_display = register_student
            self.register(s_name, "student", s_display)
            s_cookie = self.login(s_name)
            status, _, data = self.request_json(
                "POST", f"/api/activities/{aid}/registrations", None, s_cookie
            )
            self.assertEqual(status, 201, f"报名失败 {status} {data}")
        return aid

    def _user_exists(self, username: str) -> bool:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone()
            return row is not None
        finally:
            conn.close()


class ConcurrentAndBoundaryTests(_ServerCase):
    """TC-007 ~ TC-009：并发、越权与快照一致性。"""

    def test_concurrent_duplicate_registration_single_row(self) -> None:
        self.register("L_conc", "club_leader", "并发负责人")
        admin_cookie = self._ensure_admin()
        del admin_cookie
        lead_cookie = self.login("L_conc")
        aid = self.create_published_activity(lead_cookie, "并发活动")
        self.register("S_conc", "student", "并发学生")
        s_cookie = self.login("S_conc")
        status, _, _ = self.request_json("POST", f"/api/activities/{aid}/registrations", None, s_cookie)
        self.assertEqual(status, 201)
        before = _snapshot(self.db_path)["registrations"][0]
        results: list[int] = []
        lock = threading.Lock()

        def worker() -> None:
            st, _, _ = self.request_json("POST", f"/api/activities/{aid}/registrations", None, s_cookie)
            with lock:
                results.append(st)

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertTrue(all(st in (409, 503) for st in results), results)
        self.assertEqual(_snapshot(self.db_path)["registrations"][0], before)

    def test_admin_direct_leader_pages_forbidden(self) -> None:
        self._ensure_admin()
        admin_cookie = self.login("admin_e2e")
        self.register("L_page", "club_leader", "页面负责人")
        lead_cookie = self.login("L_page")
        aid = self.create_published_activity(lead_cookie, "页面活动")
        for path in ("/leader/activities", f"/leader/activities/{aid}/roster"):
            status, _, body = self.request("GET", path, cookie=admin_cookie)
            self.assertEqual(status, 403, path)
            text = body.decode("utf-8", "replace")
            self.assertNotIn("btn-create", text)
            self.assertNotIn("btn-publish", text)
        snapshot = _snapshot(self.db_path)
        for path, payload in (
            (f"/api/activities/{aid}/publish", None),
            ("/api/activities", {"title": "x", "starts_at": "2026-05-01T09:00", "location": "y", "description": "z"}),
        ):
            status, _, _ = self.request_json("POST", path, payload, admin_cookie)
            self.assertEqual(status, 403, path)
        self.assertEqual(snapshot, _snapshot(self.db_path))

    def test_http_register_returns_422_fields_when_missing(self) -> None:
        self.register("L_val", "club_leader", "校验负责人")
        cookie = self.login("L_val")
        status, _, data = self.request_json("POST", "/api/activities", {"title": "只填标题"}, cookie)
        self.assertEqual(status, 422)
        fields = data["error"].get("fields", {})
        for key in ("starts_at", "location", "description"):
            self.assertIn(key, fields)

    def test_list_pages_and_static_assets_served(self) -> None:
        for path in ("/", "/login", "/admin/login"):
            status, _, body = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn("<html", body.decode("utf-8", "replace").lower())
        status, headers, _ = self.request("GET", "/static/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("Content-Type", ""))

    def _ensure_admin(self) -> str:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT 1 FROM users WHERE username = ?", ("admin_e2e",)).fetchone()
        finally:
            conn.close()
        if row is None:
            self.register("admin_e2e", "admin", "管理员")
        return self.login("admin_e2e")


if __name__ == "__main__":
    unittest.main(verbosity=2)

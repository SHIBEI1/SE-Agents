"""端到端行为测试：注册登录角色、创建/编辑/发布、报名、名单筛选、管理员只读、
管理员写路径 403、打印页内容与筛选一致。

运行：python -m unittest tests.test_acceptance_e2e

测试自行通过 subprocess.Popen 在动态端口启动被测服务（python app.py），
使用临时 SQLite 数据库文件隔离数据，tearDownClass 中 terminate() + wait() 回收子进程。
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
from urllib.parse import quote

BASE_DIR = Path(__file__).resolve().parent.parent
APP_ENTRY = BASE_DIR / "app.py"

DEFAULT_PASSWORD = "Passw0rd!"


def _find_free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class _HttpResult:
    def __init__(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text())

    def header(self, name: str) -> Optional[str]:
        lowered = name.lower()
        for key, value in self.headers:
            if key.lower() == lowered:
                return value
        return None


def _extract_cookie_pair(set_cookie: Optional[str]) -> Optional[str]:
    """从 Set-Cookie 头中取出 name=value 对（供后续请求 Cookie 头使用）。"""
    if not set_cookie:
        return None
    first = set_cookie.split(";", 1)[0].strip()
    if not first or "=" not in first:
        return None
    return first


class AcceptanceE2ETest(unittest.TestCase):
    """端到端测试基类：启动被测服务并提供一个 HTTP 客户端封装。"""

    process: subprocess.Popen[bytes]
    port: int = 0
    db_dir: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.db_dir = tempfile.TemporaryDirectory(prefix="campus-e2e-")
        cls.port = _find_free_port()
        db_path = Path(cls.db_dir.name) / "e2e.db"

        env = os.environ.copy()
        env["HOST"] = "127.0.0.1"
        env["PORT"] = str(cls.port)
        env["DB_PATH"] = str(db_path)
        env.pop("SESSION_TTL_HOURS", None)

        cls.process = subprocess.Popen(
            [sys.executable, str(APP_ENTRY)],
            cwd=str(BASE_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        deadline = time.time() + 20.0
        while time.time() < deadline:
            if cls.process.poll() is not None:
                raise RuntimeError("被测服务启动失败，进程已退出")
            if cls._server_ready():
                break
            time.sleep(0.15)
        else:
            cls.process.terminate()
            cls.process.wait(timeout=10)
            raise RuntimeError("被测服务在超时时间内未就绪")

    @classmethod
    def tearDownClass(cls) -> None:
        process = getattr(cls, "process", None)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        db_dir = getattr(cls, "db_dir", None)
        if db_dir is not None:
            db_dir.cleanup()

    @classmethod
    def _server_ready(cls) -> bool:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=2)
            conn.request("GET", "/")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            return True
        except OSError:
            return False

    # ---- HTTP 客户端 ----

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        cookie: Optional[str] = None,
        headers: Optional[dict[str, str]] = None,
        raw_body: Optional[bytes] = None,
    ) -> _HttpResult:
        request_headers: dict[str, str] = {}
        payload: Optional[bytes] = None
        if raw_body is not None:
            payload = raw_body
            request_headers["Content-Type"] = "application/json"
        elif body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if cookie:
            request_headers["Cookie"] = cookie
        if headers:
            request_headers.update(headers)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(method, path, body=payload, headers=request_headers)
            resp = conn.getresponse()
            data = resp.read()
            header_list = resp.getheaders()
            return _HttpResult(resp.status, header_list, data)
        finally:
            conn.close()

    def request_no_redirect(self, method: str, path: str, cookie: Optional[str] = None) -> _HttpResult:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            headers = {"Cookie": cookie} if cookie else {}
            conn.request(method, path, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            return _HttpResult(resp.status, resp.getheaders(), data)
        finally:
            conn.close()

    # ---- 测试辅助 ----

    def register_user(self, username: str, role: str, display_name: str) -> _HttpResult:
        return self.request(
            "POST",
            "/api/register",
            {
                "username": username,
                "password": DEFAULT_PASSWORD,
                "role": role,
                "display_name": display_name,
            },
        )

    def register_and_login(self, username: str, role: str, display_name: str) -> str:
        reg = self.register_user(username, role, display_name)
        self.assertEqual(reg.status, 201, f"注册失败：{reg.text()}")
        login = self.request(
            "POST",
            "/api/login",
            {"username": username, "password": DEFAULT_PASSWORD},
        )
        self.assertEqual(login.status, 200, f"登录失败：{login.text()}")
        cookie = _extract_cookie_pair(login.header("Set-Cookie"))
        self.assertIsNotNone(cookie, "登录响应缺少 Set-Cookie")
        assert cookie is not None
        return cookie


class RegistrationAndLoginTests(AcceptanceE2ETest):
    def test_register_login_me_and_logout(self) -> None:
        reg = self.register_user("e2e_student_a", "student", "学生甲")
        self.assertEqual(reg.status, 201, reg.text())
        payload = reg.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["role"], "student")
        self.assertNotIn("password", json.dumps(payload["data"]))
        self.assertNotIn(DEFAULT_PASSWORD, reg.text())

        dup = self.register_user("e2e_student_a", "student", "学生甲")
        self.assertEqual(dup.status, 409, dup.text())

        wrong = self.request(
            "POST", "/api/login", {"username": "e2e_student_a", "password": "wrong-pass"}
        )
        self.assertEqual(wrong.status, 401, wrong.text())
        self.assertIsNone(wrong.header("Set-Cookie"))

        login = self.request(
            "POST", "/api/login", {"username": "e2e_student_a", "password": DEFAULT_PASSWORD}
        )
        self.assertEqual(login.status, 200, login.text())
        cookie = _extract_cookie_pair(login.header("Set-Cookie"))
        self.assertIsNotNone(cookie)
        assert cookie is not None
        self.assertNotIn(";", cookie)

        me = self.request("GET", "/api/me", cookie=cookie)
        self.assertEqual(me.status, 200, me.text())
        self.assertEqual(me.json()["data"]["role"], "student")

        logout = self.request("POST", "/api/logout", cookie=cookie)
        self.assertIn(logout.status, (200, 204), logout.text())

        after = self.request("GET", "/api/me", cookie=cookie)
        self.assertEqual(after.status, 401, after.text())

    def test_protected_page_redirects_unauthenticated(self) -> None:
        result = self.request_no_redirect("GET", "/leader/activities")
        self.assertEqual(result.status, 302, result.text())


class ActivityLifecycleTests(AcceptanceE2ETest):
    def test_create_edit_publish_and_visibility(self) -> None:
        leader_cookie = self.register_and_login("e2e_leader_a", "club_leader", "领导甲")
        student_cookie = self.register_and_login("e2e_student_b", "student", "学生乙")

        invalid = self.request(
            "POST",
            "/api/activities",
            {
                "title": "",
                "starts_at": "not-a-date",
                "location": "",
                "description": "",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(invalid.status, 422, invalid.text())
        invalid_payload = invalid.json()
        self.assertFalse(invalid_payload["ok"])
        self.assertIn("fields", invalid_payload["error"])
        self.assertTrue(invalid_payload["error"]["fields"])

        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": "社团开放日",
                "starts_at": "2026-05-01T09:00:00",
                "location": "图书馆广场",
                "description": "春季社团招新",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        created_data = created.json()["data"]
        self.assertEqual(created_data["status"], "draft")
        activity_id = created_data["id"]

        draft_list = self.request("GET", "/api/activities/published", cookie=student_cookie)
        self.assertEqual(draft_list.status, 200, draft_list.text())
        self.assertNotIn(activity_id, [item["id"] for item in draft_list.json()["data"]])

        updated = self.request(
            "PUT",
            f"/api/activities/{activity_id}",
            {
                "title": "社团开放日",
                "starts_at": "2026-05-01T10:00:00",
                "location": "图书馆广场",
                "description": "春季社团招新（更新）",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(updated.status, 200, updated.text())
        self.assertEqual(updated.json()["data"]["location"], "图书馆广场")

        published = self.request(
            "POST", f"/api/activities/{activity_id}/publish", cookie=leader_cookie
        )
        self.assertEqual(published.status, 200, published.text())
        self.assertEqual(published.json()["data"]["status"], "published")

        published_list = self.request("GET", "/api/activities/published", cookie=student_cookie)
        self.assertEqual(published_list.status, 200, published_list.text())
        self.assertIn(activity_id, [item["id"] for item in published_list.json()["data"]])

    def test_non_owner_cannot_edit_or_publish(self) -> None:
        owner_cookie = self.register_and_login("e2e_owner_x", "club_leader", "负责人甲")
        other_cookie = self.register_and_login("e2e_other_x", "club_leader", "负责人乙")

        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": "越权测试活动",
                "starts_at": "2026-06-01T09:00:00",
                "location": "操场",
                "description": "越权测试",
            },
            cookie=owner_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        activity_id = created.json()["data"]["id"]

        forbidden_edit = self.request(
            "PUT",
            f"/api/activities/{activity_id}",
            {
                "title": "被篡改",
                "starts_at": "2026-06-01T09:00:00",
                "location": "操场",
                "description": "越权测试",
            },
            cookie=other_cookie,
        )
        self.assertEqual(forbidden_edit.status, 403, forbidden_edit.text())

        forbidden_publish = self.request(
            "POST", f"/api/activities/{activity_id}/publish", cookie=other_cookie
        )
        self.assertEqual(forbidden_publish.status, 403, forbidden_publish.text())

        mine = self.request("GET", "/api/activities/mine", cookie=owner_cookie)
        self.assertEqual(mine.status, 200, mine.text())
        target = [item for item in mine.json()["data"] if item["id"] == activity_id]
        self.assertEqual(len(target), 1)
        self.assertEqual(target[0]["status"], "draft")
        self.assertEqual(target[0]["title"], "越权测试活动")


class RegistrationFlowTests(AcceptanceE2ETest):
    def _publish_activity(self, leader_cookie: str, title: str) -> int:
        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": title,
                "starts_at": "2026-05-01T09:00:00",
                "location": "图书馆广场",
                "description": "报名测试",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        activity_id = created.json()["data"]["id"]
        published = self.request(
            "POST", f"/api/activities/{activity_id}/publish", cookie=leader_cookie
        )
        self.assertEqual(published.status, 200, published.text())
        return activity_id

    def test_register_duplicate_and_role_boundaries(self) -> None:
        leader_cookie = self.register_and_login("e2e_leader_reg", "club_leader", "报名负责人")
        student_cookie = self.register_and_login("e2e_student_reg", "student", "报名学生")
        other_student_cookie = self.register_and_login("e2e_student_two", "student", "报名学生二")
        activity_id = self._publish_activity(leader_cookie, "报名测试活动")

        unauth = self.request("POST", f"/api/activities/{activity_id}/registrations")
        self.assertEqual(unauth.status, 401, unauth.text())

        leader_try = self.request(
            "POST", f"/api/activities/{activity_id}/registrations", cookie=leader_cookie
        )
        self.assertEqual(leader_try.status, 403, leader_try.text())

        ok = self.request(
            "POST", f"/api/activities/{activity_id}/registrations", cookie=student_cookie
        )
        self.assertEqual(ok.status, 201, ok.text())
        ok_data = ok.json()["data"]
        self.assertEqual(ok_data["activity_id"], activity_id)
        self.assertEqual(ok_data["status"], "registered")

        dup = self.request(
            "POST", f"/api/activities/{activity_id}/registrations", cookie=student_cookie
        )
        self.assertEqual(dup.status, 409, dup.text())

        second = self.request(
            "POST",
            f"/api/activities/{activity_id}/registrations",
            cookie=other_student_cookie,
        )
        self.assertEqual(second.status, 201, second.text())

        roster = self.request(
            "GET", f"/api/activities/{activity_id}/registrations", cookie=leader_cookie
        )
        self.assertEqual(roster.status, 200, roster.text())
        roster_data = roster.json()["data"]
        self.assertEqual(roster_data["total"], 2)
        self.assertEqual(len(roster_data["items"]), 2)

        mine = self.request("GET", "/api/me/registrations", cookie=student_cookie)
        self.assertEqual(mine.status, 200, mine.text())
        self.assertIn(activity_id, [row["activity_id"] for row in mine.json()["data"]])

    def test_register_draft_and_missing_activity_rejected(self) -> None:
        leader_cookie = self.register_and_login("e2e_leader_d", "club_leader", "草稿负责人")
        student_cookie = self.register_and_login("e2e_student_d", "student", "草稿学生")

        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": "草稿活动",
                "starts_at": "2026-05-01T09:00:00",
                "location": "图书馆",
                "description": "未发布",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        draft_id = created.json()["data"]["id"]

        rejected = self.request(
            "POST", f"/api/activities/{draft_id}/registrations", cookie=student_cookie
        )
        self.assertIn(rejected.status, (404, 422), rejected.text())

        missing = self.request(
            "POST", "/api/activities/999999/registrations", cookie=student_cookie
        )
        self.assertEqual(missing.status, 404, missing.text())


class RosterAndPrintTests(AcceptanceE2ETest):
    def _setup_roster(self, leader_name: str, activity_title: str, student_names: list[str]) -> tuple[str, int, str]:
        leader_cookie = self.register_and_login(leader_name, "club_leader", "名单负责人")
        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": activity_title,
                "starts_at": "2026-05-01T09:00:00",
                "location": "图书馆广场",
                "description": "名单测试",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        activity_id = created.json()["data"]["id"]
        published = self.request(
            "POST", f"/api/activities/{activity_id}/publish", cookie=leader_cookie
        )
        self.assertEqual(published.status, 200, published.text())

        first_student_cookie = ""
        for index, username in enumerate(student_names):
            student_cookie = self.register_and_login(username, "student", f"名单学生{index + 1}")
            if index == 0:
                first_student_cookie = student_cookie
            reg = self.request(
                "POST", f"/api/activities/{activity_id}/registrations", cookie=student_cookie
            )
            self.assertEqual(reg.status, 201, reg.text())
        return leader_cookie, activity_id, first_student_cookie

    def test_roster_requires_owner_and_filters(self) -> None:
        leader_cookie, activity_id, student_cookie = self._setup_roster(
            "e2e_roster_leader", "名单活动", ["e2e_roster_s1", "e2e_roster_s2"]
        )
        other_leader_cookie = self.register_and_login(
            "e2e_roster_other", "club_leader", "其他负责人"
        )

        unauth = self.request("GET", f"/api/activities/{activity_id}/registrations")
        self.assertEqual(unauth.status, 401, unauth.text())

        by_student = self.request(
            "GET", f"/api/activities/{activity_id}/registrations", cookie=student_cookie
        )
        self.assertEqual(by_student.status, 403, by_student.text())

        by_other = self.request(
            "GET", f"/api/activities/{activity_id}/registrations", cookie=other_leader_cookie
        )
        self.assertEqual(by_other.status, 403, by_other.text())

        filtered = self.request(
            "GET",
            f"/api/activities/{activity_id}/registrations?q=e2e_roster_s1",
            cookie=leader_cookie,
        )
        self.assertEqual(filtered.status, 200, filtered.text())
        filtered_data = filtered.json()["data"]
        self.assertEqual(filtered_data["total"], 1)
        self.assertEqual(filtered_data["items"][0]["username"], "e2e_roster_s1")

        cleared = self.request(
            "GET", f"/api/activities/{activity_id}/registrations?q=", cookie=leader_cookie
        )
        self.assertEqual(cleared.status, 200, cleared.text())
        self.assertEqual(cleared.json()["data"]["total"], 2)

    def test_empty_roster_returns_empty_items(self) -> None:
        leader_cookie = self.register_and_login("e2e_empty_leader", "club_leader", "空名单负责人")
        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": "空名单活动",
                "starts_at": "2026-05-01T09:00:00",
                "location": "图书馆",
                "description": "无人报名",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        activity_id = created.json()["data"]["id"]

        roster = self.request(
            "GET", f"/api/activities/{activity_id}/registrations", cookie=leader_cookie
        )
        self.assertEqual(roster.status, 200, roster.text())
        data = roster.json()["data"]
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["items"], [])

    def test_print_page_contains_activity_name_and_filtered_roster(self) -> None:
        leader_cookie, activity_id, _ = self._setup_roster(
            "e2e_print_leader", "社团开放日打印", ["e2e_print_s1", "e2e_print_s2"]
        )

        url = f"/activities/{activity_id}/roster/print?q={quote('e2e_print_s1')}"
        result = self.request("GET", url, cookie=leader_cookie)
        self.assertEqual(result.status, 200, result.text())
        html = result.text()
        self.assertIn("社团开放日打印", html)
        self.assertIn("e2e_print_s1", html)
        self.assertNotIn("e2e_print_s2", html)

        unauth = self.request_no_redirect("GET", f"/activities/{activity_id}/roster/print")
        self.assertIn(unauth.status, (302, 401, 403), unauth.text())

    def test_print_page_rejects_student_and_admin(self) -> None:
        leader_cookie, activity_id, student_cookie = self._setup_roster(
            "e2e_print_sec_leader", "打印权限活动", ["e2e_print_sec_s1"]
        )
        admin_cookie = self.register_and_login("e2e_print_admin", "admin", "打印管理员")

        url = f"/activities/{activity_id}/roster/print"
        by_student = self.request("GET", url, cookie=student_cookie)
        self.assertIn(by_student.status, (403, 302), by_student.text())

        by_admin = self.request("GET", url, cookie=admin_cookie)
        self.assertIn(by_admin.status, (403, 302), by_admin.text())

        by_leader = self.request("GET", url, cookie=leader_cookie)
        self.assertEqual(by_leader.status, 200, by_leader.text())


class AdminReadOnlyTests(AcceptanceE2ETest):
    def test_admin_summary_and_role_boundaries(self) -> None:
        leader_cookie = self.register_and_login("e2e_admin_leader", "club_leader", "汇总负责人")
        student_cookie = self.register_and_login("e2e_admin_student", "student", "汇总学生")
        admin_cookie = self.register_and_login("e2e_admin_user", "admin", "汇总管理员")

        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": "管理员可见活动",
                "starts_at": "2026-05-01T09:00:00",
                "location": "图书馆广场",
                "description": "汇总测试",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        activity_id = created.json()["data"]["id"]
        self.request("POST", f"/api/activities/{activity_id}/publish", cookie=leader_cookie)
        self.request("POST", f"/api/activities/{activity_id}/publish", cookie=leader_cookie)
        register = self.request(
            "POST", f"/api/activities/{activity_id}/registrations", cookie=student_cookie
        )
        self.assertEqual(register.status, 201, register.text())

        summary = self.request("GET", "/api/admin/activities", cookie=admin_cookie)
        self.assertEqual(summary.status, 200, summary.text())
        rows = summary.json()["data"]
        matched = [row for row in rows if row["id"] == activity_id]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["registration_count"], 1)

        detail = self.request(
            "GET", f"/api/admin/activities/{activity_id}", cookie=admin_cookie
        )
        self.assertEqual(detail.status, 200, detail.text())
        detail_data = detail.json()["data"]
        self.assertEqual(detail_data["registration_count"], 1)
        self.assertEqual(len(detail_data["registrations"]), 1)

        for cookie in (student_cookie, leader_cookie):
            denied_list = self.request("GET", "/api/admin/activities", cookie=cookie)
            self.assertEqual(denied_list.status, 403, denied_list.text())
            denied_detail = self.request(
                "GET", f"/api/admin/activities/{activity_id}", cookie=cookie
            )
            self.assertEqual(denied_detail.status, 403, denied_detail.text())

        admin_create = self.request(
            "POST",
            "/api/activities",
            {
                "title": "越权活动",
                "starts_at": "2026-06-01T09:00:00",
                "location": "操场",
                "description": "不应创建",
            },
            cookie=admin_cookie,
        )
        self.assertEqual(admin_create.status, 403, admin_create.text())

        admin_edit = self.request(
            "PUT",
            f"/api/activities/{activity_id}",
            {
                "title": "越权编辑",
                "starts_at": "2026-06-01T09:00:00",
                "location": "操场",
                "description": "不应编辑",
            },
            cookie=admin_cookie,
        )
        self.assertEqual(admin_edit.status, 403, admin_edit.text())

        admin_publish = self.request(
            "POST", f"/api/activities/{activity_id}/publish", cookie=admin_cookie
        )
        self.assertEqual(admin_publish.status, 403, admin_publish.text())

        admin_register = self.request(
            "POST", f"/api/activities/{activity_id}/registrations", cookie=admin_cookie
        )
        self.assertEqual(admin_register.status, 403, admin_register.text())

        after = self.request("GET", "/api/admin/activities", cookie=admin_cookie)
        self.assertEqual(after.status, 200, after.text())
        after_row = [row for row in after.json()["data"] if row["id"] == activity_id]
        self.assertEqual(len(after_row), 1)
        self.assertEqual(after_row[0]["registration_count"], 1)
        self.assertEqual(after_row[0]["title"], "管理员可见活动")

    def test_admin_cannot_open_leader_pages(self) -> None:
        admin_cookie = self.register_and_login("e2e_admin_page", "admin", "页面管理员")
        leader_cookie = self.register_and_login("e2e_admin_page_leader", "club_leader", "页面负责人")

        created = self.request(
            "POST",
            "/api/activities",
            {
                "title": "页面权限活动",
                "starts_at": "2026-05-01T09:00:00",
                "location": "图书馆",
                "description": "页面权限",
            },
            cookie=leader_cookie,
        )
        self.assertEqual(created.status, 201, created.text())
        activity_id = created.json()["data"]["id"]

        for path in (
            "/leader/activities",
            f"/leader/activities/{activity_id}",
            f"/leader/activities/{activity_id}/roster",
        ):
            result = self.request("GET", path, cookie=admin_cookie)
            self.assertIn(result.status, (403, 302), f"{path} -> {result.status}")

        allowed = self.request("GET", "/admin/activities", cookie=admin_cookie)
        self.assertEqual(allowed.status, 200, allowed.text())


if __name__ == "__main__":
    unittest.main()

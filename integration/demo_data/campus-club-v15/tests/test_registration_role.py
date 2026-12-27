"""自动化测试：报名唯一约束、并发重复报名、锁冲突 503 回滚、名单隔离、管理员只读与写接口 403。

测试直接调用服务层与 HTTP 分发层，使用隔离的临时数据库，不依赖外部服务。
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import admin_service  # noqa: E402
import app  # noqa: E402
import auth_service  # noqa: E402
import db  # noqa: E402
import registration_service  # noqa: E402
import roster_service  # noqa: E402

ADMIN_PASSWORD = "adminpass123"
LEADER_PASSWORD = "leaderpass123"
STUDENT_PASSWORD = "studentpass123"


def _activity_payload(**overrides):
    payload = {
        "title": "招新开放日",
        "starts_at": "2026-05-01T09:00:00",
        "location": "体育馆",
        "description": "社团招新",
    }
    payload.update(overrides)
    return payload


class BaseDbTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="campus_reg_")
        self.db_path = str(Path(self.tmpdir) / "test.db")
        old = os.environ.get("DB_PATH")
        os.environ["DB_PATH"] = self.db_path
        self._old_db_path = old
        db.init_db(self.db_path)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        try:
            if self._old_db_path is None:
                os.environ.pop("DB_PATH", None)
            else:
                os.environ["DB_PATH"] = self._old_db_path
        except Exception:
            pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    # -- 帮助函数 ---------------------------------------------------------
    def register_and_login(self, username, password, role, display_name):
        auth_service.register_user(
            {
                "username": username,
                "password": password,
                "role": role,
                "display_name": display_name,
            },
            self.db_path,
        )
        user, session_id = auth_service.login_user(
            {"username": username, "password": password}, self.db_path
        )
        return user, session_id

    def create_leader(self, username="leader_demo", display_name="李负责人"):
        return self.register_and_login(username, LEADER_PASSWORD, "club_leader", display_name)

    def create_student(self, username="student_demo", display_name="王同学"):
        return self.register_and_login(username, STUDENT_PASSWORD, "student", display_name)

    def create_admin(self, username="admin", display_name="管理员"):
        return self.register_and_login(username, ADMIN_PASSWORD, "admin", display_name)

    def create_published_activity(self, leader_user, **overrides):
        import activity_service  # 局部导入避免顶层循环依赖
        import activity_service  # 局部导入避免顶层循环依赖

        created = activity_service.create_activity(leader_user, _activity_payload(**overrides), self.db_path)
        published = activity_service.publish_activity(leader_user, created["id"], self.db_path)
        return published

    def cookie_header(self, session_id):
        return f"session_id={session_id}"


class RegistrationUniquenessTests(BaseDbTestCase):
    def setUp(self):
        super().setUp()
        self.leader, self.leader_session = self.create_leader()
        self.student, self.student_session = self.create_student()
        self.activity = self.create_published_activity(self.leader)

    def test_student_register_then_duplicate_conflict(self):
        result = registration_service.register_activity(
            self.student, self.activity["id"], self.db_path
        )
        self.assertEqual(result["status"], "registered")
        self.assertEqual(result["activity_id"], self.activity["id"])
        self.assertEqual(result["student_id"], self.student["user_id"])

        with self.assertRaises(registration_service.ConflictError):
            registration_service.register_activity(self.student, self.activity["id"], self.db_path)

        rows = db.query_all(
            "SELECT id FROM registrations WHERE activity_id = ? AND student_id = ?",
            (self.activity["id"], self.student["user_id"]),
            self.db_path,
        )
        self.assertEqual(len(rows), 1)

    def test_different_students_both_register(self):
        other, _ = self.create_student("student_two", "赵同学")
        first = registration_service.register_activity(self.student, self.activity["id"], self.db_path)
        second = registration_service.register_activity(other, self.activity["id"], self.db_path)
        self.assertNotEqual(first["student_id"], second["student_id"])
        rows = db.query_all(
            "SELECT student_id FROM registrations WHERE activity_id = ?",
            (self.activity["id"],),
            self.db_path,
        )
        self.assertEqual(len(rows), 2)

    def test_register_draft_activity_rejected(self):
        import activity_service

        draft = activity_service.create_activity(self.leader, _activity_payload(title="草稿活动"), self.db_path)
        self.assertEqual(draft["status"], "draft")
        with self.assertRaises(registration_service.ValidationError):
            registration_service.register_activity(self.student, draft["id"], self.db_path)
        rows = db.query_all(
            "SELECT id FROM registrations WHERE activity_id = ?", (draft["id"],), self.db_path
        )
        self.assertEqual(rows, [])

    def test_register_missing_activity_rejected(self):
        with self.assertRaises(registration_service.NotFoundError):
            registration_service.register_activity(self.student, 999999, self.db_path)

    def test_non_student_cannot_register(self):
        admin, _ = self.create_admin()
        with self.assertRaises(registration_service.ForbiddenError):
            registration_service.register_activity(admin, self.activity["id"], self.db_path)
        with self.assertRaises(registration_service.ForbiddenError):
            registration_service.register_activity(self.leader, self.activity["id"], self.db_path)

    def test_my_registrations_lists_only_current_student(self):
        registration_service.register_activity(self.student, self.activity["id"], self.db_path)
        other, _ = self.create_student("student_two", "赵同学")
        mine = registration_service.list_my_registrations(self.student, self.db_path)
        other_regs = registration_service.list_my_registrations(other, self.db_path)
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["activity_id"], self.activity["id"])
        self.assertEqual(other_regs, [])


class ConcurrentRegistrationTests(BaseDbTestCase):
    def setUp(self):
        super().setUp()
        self.leader, _ = self.create_leader()
        self.student, _ = self.create_student()
        self.activity = self.create_published_activity(self.leader)

    def test_concurrent_duplicate_registrations_create_single_row(self):
        outcomes = []
        lock = threading.Lock()
        barrier = threading.Barrier(4)

        def worker():
            barrier.wait()
            try:
                registration_service.register_activity(self.student, self.activity["id"], self.db_path)
                with lock:
                    outcomes.append("ok")
            except registration_service.ConflictError:
                with lock:
                    outcomes.append("conflict")
            except db.BusyError:
                with lock:
                    outcomes.append("busy")

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive(), "并发报名线程未在超时内结束")

        self.assertIn("ok", outcomes)
        self.assertNotIn("busy", outcomes)
        rows = db.query_all(
            "SELECT id FROM registrations WHERE activity_id = ? AND student_id = ?",
            (self.activity["id"], self.student["user_id"]),
            self.db_path,
        )
        self.assertEqual(len(rows), 1)


class BusyConflictTests(BaseDbTestCase):
    """写事务锁冲突重试耗尽后回落 BusyError 并整体回滚，HTTP 层转换为 503。"""

    def setUp(self):
        super().setUp()
        self.leader, self.leader_session = self.create_leader()
        self.student, self.student_session = self.create_student()
        self.activity = self.create_published_activity(self.leader)

    def _hold_write_lock(self):
        holder = sqlite3.connect(self.db_path, timeout=0.1, isolation_level=None)
        holder.execute("BEGIN IMMEDIATE")
        return holder

    def test_lock_conflict_raises_busy_and_rolls_back(self):
        holder = self._hold_write_lock()
        try:
            with self.assertRaises(db.BusyError):
                registration_service.register_activity(self.student, self.activity["id"], self.db_path)
        finally:
            try:
                holder.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            holder.close()

        rows = db.query_all(
            "SELECT id FROM registrations WHERE activity_id = ? AND student_id = ?",
            (self.activity["id"], self.student["user_id"]),
            self.db_path,
        )
        self.assertEqual(rows, [], "锁冲突失败后不应留下半条报名记录")

    def test_http_register_returns_503_when_locked(self):
        holder = self._hold_write_lock()
        try:
            status, headers, body = app.handle_request(
                "POST",
                f"/api/activities/{self.activity['id']}/registrations",
                b"",
                self.cookie_header(self.student_session),
                self.db_path,
            )
        finally:
            try:
                holder.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            holder.close()
        self.assertEqual(status, 503)
        payload = json.loads(body.decode("utf-8"))
        self.assertFalse(payload["ok"])
        self.assertIn("BUSY", payload["error"]["code"])


class RosterIsolationTests(BaseDbTestCase):
    def setUp(self):
        super().setUp()
        self.leader, self.leader_session = self.create_leader()
        self.other_leader, self.other_session = self.create_leader("leader_two", "张负责人")
        self.student, self.student_session = self.create_student()
        self.activity = self.create_published_activity(self.leader)
        registration_service.register_activity(self.student, self.activity["id"], self.db_path)

    def test_owner_can_view_roster_and_filter(self):
        data = roster_service.get_roster(self.leader, self.activity["id"], "", self.db_path)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["username"], self.student["username"])
        filtered = roster_service.get_roster(self.leader, self.activity["id"], "王", self.db_path)
        self.assertEqual(filtered["total"], 1)
        empty = roster_service.get_roster(self.leader, self.activity["id"], "不存在关键词", self.db_path)
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["items"], [])

    def test_other_leader_cannot_view_roster(self):
        with self.assertRaises(roster_service.ForbiddenError):
            roster_service.get_roster(self.other_leader, self.activity["id"], "", self.db_path)

    def test_student_and_admin_cannot_view_roster(self):
        admin, _ = self.create_admin()
        with self.assertRaises(roster_service.ForbiddenError):
            roster_service.get_roster(self.student, self.activity["id"], "", self.db_path)
        with self.assertRaises(roster_service.ForbiddenError):
            roster_service.get_roster(admin, self.activity["id"], "", self.db_path)

    def test_http_roster_returns_403_for_student_and_non_owner(self):
        for session in (self.student_session, self.other_session):
            status, _headers, body = app.handle_request(
                "GET",
                f"/api/activities/{self.activity['id']}/registrations",
                b"",
                self.cookie_header(session),
                self.db_path,
            )
            self.assertEqual(status, 403)
            payload = json.loads(body.decode("utf-8"))
            self.assertFalse(payload["ok"])
            self.assertNotIn("student_demo", body.decode("utf-8"))

    def test_http_roster_returns_401_when_unauthenticated(self):
        status, _headers, _body = app.handle_request(
            "GET",
            f"/api/activities/{self.activity['id']}/registrations",
            b"",
            None,
            self.db_path,
        )
        self.assertEqual(status, 401)

    def test_empty_roster_has_zero_total(self):
        import activity_service

        empty_activity = self.create_published_activity(self.leader, title="空名单活动")
        data = roster_service.get_roster(self.leader, empty_activity["id"], "", self.db_path)
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["activity"]["title"], "空名单活动")


class AdminReadonlyBoundaryTests(BaseDbTestCase):
    def setUp(self):
        super().setUp()
        self.leader, self.leader_session = self.create_leader()
        self.student, self.student_session = self.create_student()
        self.admin, self.admin_session = self.create_admin()
        self.activity = self.create_published_activity(self.leader)
        registration_service.register_activity(self.student, self.activity["id"], self.db_path)

    def test_admin_lists_all_activities_with_registration_count(self):
        data = admin_service.list_all_activities(self.admin, self.db_path)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["title"], "招新开放日")
        self.assertEqual(data[0]["registration_count"], 1)

    def test_admin_detail_returns_student_summary(self):
        detail = admin_service.get_activity_summary(self.admin, self.activity["id"], self.db_path)
        self.assertEqual(detail["id"], self.activity["id"])
        self.assertEqual(detail["registration_count"], 1)
        students = detail.get("students") or detail.get("items") or []
        self.assertTrue(any(s.get("username") == self.student["username"] for s in students))

    def test_non_admin_cannot_read_summary(self):
        for user in (self.student, self.leader):
            with self.assertRaises(auth_service.ForbiddenError):
                admin_service.list_all_activities(user, self.db_path)

    def test_admin_write_paths_return_403_and_data_unchanged(self):
        before = db.query_all("SELECT id, title, status FROM activities ORDER BY id", (), self.db_path)
        regs_before = db.query_all("SELECT id FROM registrations ORDER BY id", (), self.db_path)
        cookie = self.cookie_header(self.admin_session)

        writes = [
            (
                "POST",
                "/api/activities",
                json.dumps(_activity_payload(title="管理员创建")).encode("utf-8"),
            ),
            (
                "PUT",
                f"/api/activities/{self.activity['id']}",
                json.dumps(_activity_payload(title="管理员修改")).encode("utf-8"),
            ),
            ("POST", f"/api/activities/{self.activity['id']}/publish", b""),
            ("POST", f"/api/activities/{self.activity['id']}/registrations", b""),
        ]
        for method, path, body in writes:
            status, _headers, resp = app.handle_request(method, path, body, cookie, self.db_path)
            self.assertEqual(status, 403, f"{method} {path} 应返回 403，实际 {status}")
            payload = json.loads(resp.decode("utf-8"))
            self.assertFalse(payload["ok"])

        after = db.query_all("SELECT id, title, status FROM activities ORDER BY id", (), self.db_path)
        regs_after = db.query_all("SELECT id FROM registrations ORDER BY id", (), self.db_path)
        self.assertEqual([tuple(r) for r in before], [tuple(r) for r in after])
        self.assertEqual([tuple(r) for r in regs_before], [tuple(r) for r in regs_after])

    def test_admin_view_is_readonly_no_writes(self):
        before = db.query_all("SELECT id, status FROM activities ORDER BY id", (), self.db_path)
        admin_service.list_all_activities(self.admin, self.db_path)
        admin_service.get_activity_summary(self.admin, self.activity["id"], self.db_path)
        after = db.query_all("SELECT id, status FROM activities ORDER BY id", (), self.db_path)
        self.assertEqual([tuple(r) for r in before], [tuple(r) for r in after])

    def test_http_admin_list_requires_admin(self):
        status, _h, _b = app.handle_request(
            "GET", "/api/admin/activities", b"", self.cookie_header(self.student_session), self.db_path
        )
        self.assertEqual(status, 403)
        status, _h, _b = app.handle_request("GET", "/api/admin/activities", b"", None, self.db_path)
        self.assertEqual(status, 401)
        status, _h, body = app.handle_request(
            "GET", "/api/admin/activities", b"", self.cookie_header(self.admin_session), self.db_path
        )
        self.assertEqual(status, 200)
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"][0]["registration_count"], 1)


if __name__ == "__main__":
    unittest.main()

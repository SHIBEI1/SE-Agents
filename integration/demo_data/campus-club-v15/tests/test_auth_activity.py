"""自动化测试：注册登录、重复用户名、角色越权、活动草稿/编辑/发布与字段错误。

本模块仅使用标准库 unittest 与临时 SQLite 数据库，直接调用服务层与 HTTP 分发函数，
不启动常驻服务进程，因此无需端口等待与子进程回收。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import activity_service  # noqa: E402
import auth_service  # noqa: E402
import db  # noqa: E402
import registration_service  # noqa: E402

LEADER_PASSWORD = "pass1234"
STUDENT_PASSWORD = "pass1234"
ADMIN_PASSWORD = "admin1234"


class BaseDbTestCase(unittest.TestCase):
    """为每个测试准备独立的临时数据库。"""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, "test_app.db")
        self._prev_db_path = os.environ.get("DB_PATH")
        os.environ["DB_PATH"] = self.db_path
        db.ensure_initialized(self.db_path)

    def tearDown(self) -> None:
        if self._prev_db_path is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = self._prev_db_path
        # 清理本测试创建的数据库文件，确保 Windows 下临时目录可删除。
        try:
            self._tmpdir.cleanup()
        except OSError:
            pass

    # 辅助方法：注册并登录，返回 (user, session_id, cookie_header)
    def register_and_login(
        self,
        username: str,
        password: str,
        role: str,
        display_name: str,
    ) -> tuple[dict, str, str]:
        payload = {
            "username": username,
            "password": password,
            "role": role,
            "display_name": display_name,
        }
        user = auth_service.register_user(payload, self.db_path)
        login_user, session_id = auth_service.login_user(
            {"username": username, "password": password}, self.db_path
        )
        cookie_header = f"session_id={session_id}"
        return login_user, session_id, cookie_header

    def create_leader(self) -> tuple[dict, str, str]:
        return self.register_and_login(
            "leader_alpha", LEADER_PASSWORD, "club_leader", "李负责人"
        )

    def create_student(self) -> tuple[dict, str, str]:
        return self.register_and_login(
            "student_alpha", STUDENT_PASSWORD, "student", "王同学"
        )

    def create_admin(self) -> tuple[dict, str, str]:
        return self.register_and_login(
            "admin_alpha", ADMIN_PASSWORD, "admin", "张管理员"
        )


def _activity_payload(**overrides: object) -> dict:
    payload: dict = {
        "title": "招新开放日",
        "starts_at": "2026-05-01T09:00:00",
        "location": "体育馆",
        "description": "社团招新说明",
    }
    payload.update(overrides)
    return payload


class RegistrationLoginTests(BaseDbTestCase):
    def test_register_returns_public_user_without_password(self) -> None:
        payload = {
            "username": "student_one",
            "password": STUDENT_PASSWORD,
            "role": "student",
            "display_name": "学生甲",
        }
        user = auth_service.register_user(payload, self.db_path)
        self.assertIn("user_id", user)
        self.assertEqual(user["username"], "student_one")
        self.assertEqual(user["role"], "student")
        self.assertEqual(user["display_name"], "学生甲")
        self.assertNotIn("password", user)
        self.assertNotIn("password_hash", user)

    def test_register_duplicate_username_conflict(self) -> None:
        payload = {
            "username": "dup_user",
            "password": STUDENT_PASSWORD,
            "role": "student",
            "display_name": "重复用户",
        }
        auth_service.register_user(payload, self.db_path)
        with self.assertRaises(auth_service.ConflictError):
            auth_service.register_user(payload, self.db_path)
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM users WHERE username = ?",
            ("dup_user",),
            self.db_path,
        )
        self.assertIsNotNone(row)
        self.assertEqual(row["c"], 1)

    def test_register_validation_errors(self) -> None:
        with self.assertRaises(auth_service.ValidationError) as ctx:
            auth_service.register_user(
                {
                    "username": "",
                    "password": "123",
                    "role": "teacher",
                    "display_name": "",
                },
                self.db_path,
            )
        fields = getattr(ctx.exception, "fields", {})
        for key in ("username", "password", "role", "display_name"):
            self.assertIn(key, fields)

    def test_login_success_and_session_identifies_role(self) -> None:
        self.create_leader()
        user, session_id = auth_service.login_user(
            {"username": "leader_alpha", "password": LEADER_PASSWORD},
            self.db_path,
        )
        self.assertTrue(session_id)
        self.assertEqual(user["role"], "club_leader")
        session_user = auth_service.require_session(
            f"session_id={session_id}", self.db_path
        )
        self.assertEqual(session_user["user_id"], user["user_id"])
        self.assertEqual(session_user["role"], "club_leader")

    def test_login_wrong_password_no_session_created(self) -> None:
        self.create_leader()
        with self.assertRaises(auth_service.CredentialsError):
            auth_service.login_user(
                {"username": "leader_alpha", "password": "wrong-pass"},
                self.db_path,
            )
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM sessions", (), self.db_path
        )
        self.assertIsNotNone(row)
        self.assertEqual(row["c"], 1)

    def test_require_session_rejects_missing_or_invalid(self) -> None:
        with self.assertRaises(auth_service.UnauthenticatedError):
            auth_service.require_session(None, self.db_path)
        with self.assertRaises(auth_service.UnauthenticatedError):
            auth_service.require_session("session_id=not-exist", self.db_path)


class RoleBoundaryTests(BaseDbTestCase):
    def test_student_cannot_create_activity(self) -> None:
        student, _sid, _cookie = self.create_student()
        with self.assertRaises(activity_service.ForbiddenError):
            activity_service.create_activity(
                student, _activity_payload(), self.db_path
            )
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM activities", (), self.db_path
        )
        self.assertEqual(row["c"], 0)

    def test_admin_cannot_create_or_publish_activity(self) -> None:
        admin, _sid, _cookie = self.create_admin()
        with self.assertRaises(activity_service.ForbiddenError):
            activity_service.create_activity(
                admin, _activity_payload(), self.db_path
            )
        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        with self.assertRaises(activity_service.ForbiddenError):
            activity_service.publish_activity(
                admin, activity["id"], self.db_path
            )
        row = db.query_one(
            "SELECT status FROM activities WHERE id = ?",
            (activity["id"],),
            self.db_path,
        )
        self.assertEqual(row["status"], "draft")

    def test_admin_cannot_register_activity(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        activity_service.publish_activity(leader, activity["id"], self.db_path)
        admin, _asid, _acookie = self.create_admin()
        with self.assertRaises(registration_service.ForbiddenError):
            registration_service.register_activity(
                admin, activity["id"], self.db_path
            )
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM registrations", (), self.db_path
        )
        self.assertEqual(row["c"], 0)

    def test_leader_cannot_edit_or_publish_other_leader_activity(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        other, _osid, _ocookie = self.register_and_login(
            "leader_beta", LEADER_PASSWORD, "club_leader", "赵负责人"
        )
        with self.assertRaises(activity_service.ForbiddenError):
            activity_service.update_activity(
                other, activity["id"], _activity_payload(title="被篡改"), self.db_path
            )
        with self.assertRaises(activity_service.ForbiddenError):
            activity_service.publish_activity(
                other, activity["id"], self.db_path
            )
        row = db.query_one(
            "SELECT title, status FROM activities WHERE id = ?",
            (activity["id"],),
            self.db_path,
        )
        self.assertEqual(row["title"], "招新开放日")
        self.assertEqual(row["status"], "draft")

    def test_student_cannot_view_roster(self) -> None:
        import roster_service

        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        student, _ssid, _scookie = self.create_student()
        with self.assertRaises(roster_service.ForbiddenError):
            roster_service.get_roster(
                student, activity["id"], "", self.db_path
            )

    def test_non_admin_cannot_list_admin_summary(self) -> None:
        import admin_service

        student, _ssid, _scookie = self.create_student()
        with self.assertRaises(auth_service.ForbiddenError):
            admin_service.list_all_activities(student, self.db_path)
        leader, _lsid, _lcookie = self.create_leader()
        with self.assertRaises(auth_service.ForbiddenError):
            admin_service.list_all_activities(leader, self.db_path)


class ActivityLifecycleTests(BaseDbTestCase):
    def test_create_activity_is_draft_and_owner_only(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        self.assertEqual(activity["status"], "draft")
        self.assertEqual(activity["title"], "招新开放日")
        mine = activity_service.list_my_activities(leader, self.db_path)
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["id"], activity["id"])

    def test_draft_not_visible_to_student_until_published(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        student, _ssid, _scookie = self.create_student()
        self.assertEqual(
            registration_service.list_published_activities(
                student, self.db_path
            ),
            [],
        )
        published = activity_service.publish_activity(
            leader, activity["id"], self.db_path
        )
        self.assertEqual(published["status"], "published")
        self.assertIsNotNone(published.get("published_at"))
        published_list = registration_service.list_published_activities(
            student, self.db_path
        )
        self.assertEqual(len(published_list), 1)
        self.assertEqual(published_list[0]["id"], activity["id"])

    def test_update_activity_changes_fields(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        updated = activity_service.update_activity(
            leader,
            activity["id"],
            _activity_payload(title="更新后的活动", location="礼堂"),
            self.db_path,
        )
        self.assertEqual(updated["title"], "更新后的活动")
        self.assertEqual(updated["location"], "礼堂")
        row = db.query_one(
            "SELECT title, location FROM activities WHERE id = ?",
            (activity["id"],),
            self.db_path,
        )
        self.assertEqual(row["title"], "更新后的活动")
        self.assertEqual(row["location"], "礼堂")

    def test_create_activity_missing_fields_reports_each_field(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        with self.assertRaises(activity_service.ValidationError) as ctx:
            activity_service.create_activity(leader, {}, self.db_path)
        fields = getattr(ctx.exception, "fields", {})
        for key in ("title", "starts_at", "location", "description"):
            self.assertIn(key, fields)

    def test_create_activity_plain_date_starts_at_rejected(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        with self.assertRaises(activity_service.ValidationError) as ctx:
            activity_service.create_activity(
                leader, _activity_payload(starts_at="2026-05-01"), self.db_path
            )
        fields = getattr(ctx.exception, "fields", {})
        self.assertIn("starts_at", fields)
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM activities", (), self.db_path
        )
        self.assertEqual(row["c"], 0)

    def test_create_activity_empty_starts_at_rejected(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        with self.assertRaises(activity_service.ValidationError) as ctx:
            activity_service.create_activity(
                leader, _activity_payload(starts_at=""), self.db_path
            )
        self.assertIn("starts_at", getattr(ctx.exception, "fields", {}))

    def test_publish_missing_activity_raises_not_found(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        with self.assertRaises(activity_service.NotFoundError):
            activity_service.publish_activity(leader, 999999, self.db_path)


class RegistrationUniquenessTests(BaseDbTestCase):
    def _published_activity(self) -> tuple[dict, dict]:
        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        activity = activity_service.publish_activity(
            leader, activity["id"], self.db_path
        )
        return leader, activity

    def test_student_register_then_duplicate_conflict(self) -> None:
        _leader, activity = self._published_activity()
        student, _ssid, _scookie = self.create_student()
        first = registration_service.register_activity(
            student, activity["id"], self.db_path
        )
        self.assertEqual(first["status"], "registered")
        with self.assertRaises(registration_service.ConflictError):
            registration_service.register_activity(
                student, activity["id"], self.db_path
            )
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM registrations WHERE activity_id = ?",
            (activity["id"],),
            self.db_path,
        )
        self.assertEqual(row["c"], 1)

    def test_different_students_both_register(self) -> None:
        _leader, activity = self._published_activity()
        student_a, _asid, _acookie = self.create_student()
        student_b, _bsid, _bcookie = self.register_and_login(
            "student_beta", STUDENT_PASSWORD, "student", "李同学"
        )
        registration_service.register_activity(
            student_a, activity["id"], self.db_path
        )
        registration_service.register_activity(
            student_b, activity["id"], self.db_path
        )
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM registrations WHERE activity_id = ?",
            (activity["id"],),
            self.db_path,
        )
        self.assertEqual(row["c"], 2)

    def test_register_draft_activity_rejected(self) -> None:
        leader, _lsid, _lcookie = self.create_leader()
        draft = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        student, _ssid, _scookie = self.create_student()
        with self.assertRaises(registration_service.ValidationError):
            registration_service.register_activity(
                student, draft["id"], self.db_path
            )
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM registrations", (), self.db_path
        )
        self.assertEqual(row["c"], 0)

    def test_register_missing_activity_rejected(self) -> None:
        student, _ssid, _scookie = self.create_student()
        with self.assertRaises(registration_service.NotFoundError):
            registration_service.register_activity(student, 999999, self.db_path)

    def test_my_registrations_lists_only_current_student(self) -> None:
        _leader, activity = self._published_activity()
        student, _ssid, _scookie = self.create_student()
        other, _osid, _ocookie = self.register_and_login(
            "student_gamma", STUDENT_PASSWORD, "student", "周同学"
        )
        registration_service.register_activity(
            student, activity["id"], self.db_path
        )
        mine = registration_service.list_my_registrations(
            student, self.db_path
        )
        self.assertEqual(len(mine), 1)
        other_mine = registration_service.list_my_registrations(
            other, self.db_path
        )
        self.assertEqual(other_mine, [])


class RosterFilterTests(BaseDbTestCase):
    def test_roster_filters_by_display_name_and_username(self) -> None:
        import roster_service

        leader, _lsid, _lcookie = self.create_leader()
        activity = activity_service.create_activity(
            leader, _activity_payload(), self.db_path
        )
        activity = activity_service.publish_activity(
            leader, activity["id"], self.db_path
        )
        student_a, _asid, _acookie = self.create_student()
        student_b, _bsid, _bcookie = self.register_and_login(
            "student_beta", STUDENT_PASSWORD, "student", "李同学"
        )
        registration_service.register_activity(
            student_a, activity["id"], self.db_path
        )
        registration_service.register_activity(
            student_b, activity["id"], self.db_path
        )
        full = roster_service.get_roster(
            leader, activity["id"], "", self.db_path
        )
        self.assertEqual(full["total"], 2)
        by_name = roster_service.get_roster(
            leader, activity["id"], "李", self.db_path
        )
        self.assertEqual(by_name["total"], 1)
        self.assertEqual(by_name["items"][0]["username"], "student_beta")
        by_username = roster_service.get_roster(
            leader, activity["id"], "student_alpha", self.db_path
        )
        self.assertEqual(by_username["total"], 1)
        self.assertEqual(
            by_username["items"][0]["display_name"], "王同学"
        )
        empty = roster_service.get_roster(
            leader, activity["id"], "不存在的关键词", self.db_path
        )
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["items"], [])


if __name__ == "__main__":
    unittest.main()

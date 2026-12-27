"""自动化测试：重复报名 409 唯一约束、不同学生报名、未发布/不存在活动、并发与写锁 503 回滚。

设计说明：
- 直接调用服务层函数（services.registration_service），使用隔离的临时 SQLite 数据库。
- 每个用例前设置 DB_PATH 环境变量指向临时文件并执行 init_db()，用例结束后还原环境变量并删除临时目录。
- 测试账号通过 db.write_transaction() 直接写入 users/sessions，避免依赖 HTTP 层。
- 验证重复报名触发数据库 UNIQUE(activity_id, student_id) 约束，返回 409 且记录数不变。
- 验证不同学生可分别报名同一活动。
- 验证未发布或不存在活动报名被拒绝且不产生记录。
- 验证写锁等待超时返回 503 且事务回滚（模拟另一个连接持有 BEGIN IMMEDIATE 写锁）。
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import db
from services.auth_service import load_session
from services.registration_service import (
    list_my_registrations,
    list_published_activities,
    register_activity,
)
from validation import (
    ApiError,
    ERROR_CONFLICT,
    ERROR_NOT_FOUND,
    ERROR_UNAVAILABLE,
    ERROR_VALIDATION,
)

_TS_FORMAT = "%Y-%m-%dT%H:%M:%S"


def _now_text(offset_hours: int = 0) -> str:
    return (datetime.now() + timedelta(hours=offset_hours)).strftime(_TS_FORMAT)


def _make_headers(session_id: str) -> dict[str, str]:
    return {"Cookie": f"session_id={session_id}"}


class RegistrationTestCase(unittest.TestCase):
    """报名相关测试基类：负责临时数据库与账号/活动数据初始化。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._old_db_path = os.environ.get("DB_PATH")
        os.environ["DB_PATH"] = str(Path(cls._tmp_dir.name) / "test_registration.db")
        db.init_db()
        cls._create_base_data()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._old_db_path is None:
            os.environ.pop("DB_PATH", None)
        else:
            os.environ["DB_PATH"] = cls._old_db_path
        cls._tmp_dir.cleanup()

    @classmethod
    def _create_base_data(cls) -> None:
        """创建两个学生、一个负责人、三个会话与多个测试活动。"""
        now_text = _now_text()
        with db.write_transaction() as conn:
            cls.student_a_id = _insert_user(conn, "stu_a", "student", "学生甲", now_text)
            cls.student_b_id = _insert_user(conn, "stu_b", "student", "学生乙", now_text)
            cls.leader_id = _insert_user(conn, "leader_x", "club_leader", "负责人甲", now_text)

            cls.session_a = _insert_session(conn, cls.student_a_id, now_text)
            cls.session_b = _insert_session(conn, cls.student_b_id, now_text)
            cls.leader_session = _insert_session(conn, cls.leader_id, now_text)

            cls.published_activity_id = _insert_activity(
                conn,
                cls.leader_id,
                "已发布活动",
                "published",
                now_text,
            )
            cls.other_published_id = _insert_activity(
                conn,
                cls.leader_id,
                "另一个已发布活动",
                "published",
                now_text,
            )
            cls.draft_activity_id = _insert_activity(
                conn,
                cls.leader_id,
                "草稿活动",
                "draft",
                now_text,
            )

    def setUp(self) -> None:
        # 每个用例清理报名记录，避免相互影响（保留账号与活动）。
        with db.write_transaction() as conn:
            conn.execute("DELETE FROM registrations")

    # ---- 辅助断言 ----

    def _count_registrations(self, activity_id: int | None = None) -> int:
        with db.read_connection() as conn:
            if activity_id is None:
                row = conn.execute("SELECT COUNT(*) AS c FROM registrations").fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM registrations WHERE activity_id = ?",
                    (activity_id,),
                ).fetchone()
        return int(row["c"])

    def _list_registrations(self, activity_id: int) -> list[sqlite3.Row]:
        with db.read_connection() as conn:
            rows = conn.execute(
                "SELECT activity_id, student_id, status, registered_at "
                "FROM registrations WHERE activity_id = ? ORDER BY id ASC",
                (activity_id,),
            ).fetchall()
        return list(rows)


class RegisterSuccessTests(RegistrationTestCase):
    def test_register_published_activity_success(self) -> None:
        result = register_activity(
            _make_headers(self.session_a), self.published_activity_id
        )
        self.assertEqual(result["activity_id"], self.published_activity_id)
        self.assertEqual(result["student_id"], self.student_a_id)
        self.assertEqual(result["status"], "registered")
        self.assertTrue(result["registered_at"])
        self.assertEqual(self._count_registrations(self.published_activity_id), 1)

    def test_different_students_register_same_activity(self) -> None:
        register_activity(_make_headers(self.session_a), self.published_activity_id)
        register_activity(_make_headers(self.session_b), self.published_activity_id)

        rows = self._list_registrations(self.published_activity_id)
        self.assertEqual(len(rows), 2)
        student_ids = {row["student_id"] for row in rows}
        self.assertEqual(student_ids, {self.student_a_id, self.student_b_id})
        for row in rows:
            self.assertEqual(row["status"], "registered")

    def test_same_student_registers_two_activities(self) -> None:
        register_activity(_make_headers(self.session_a), self.published_activity_id)
        register_activity(_make_headers(self.session_a), self.other_published_id)

        self.assertEqual(self._count_registrations(self.published_activity_id), 1)
        self.assertEqual(self._count_registrations(self.other_published_id), 1)

    def test_list_my_registrations_returns_joined_title(self) -> None:
        register_activity(_make_headers(self.session_a), self.published_activity_id)
        items = list_my_registrations(_make_headers(self.session_a))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["activity_id"], self.published_activity_id)
        self.assertEqual(items[0]["title"], "已发布活动")
        self.assertEqual(items[0]["status"], "registered")
        self.assertTrue(items[0]["registered_at"])

    def test_list_published_activities_excludes_draft(self) -> None:
        items = list_published_activities(_make_headers(self.session_a))
        ids = [item["id"] for item in items]
        self.assertIn(self.published_activity_id, ids)
        self.assertIn(self.other_published_id, ids)
        self.assertNotIn(self.draft_activity_id, ids)
        for item in items:
            self.assertNotIn("status", item)
            self.assertNotIn("owner_id", item)


class DuplicateRegistrationTests(RegistrationTestCase):
    def test_duplicate_registration_rejected_with_conflict(self) -> None:
        register_activity(_make_headers(self.session_a), self.published_activity_id)
        self.assertEqual(self._count_registrations(self.published_activity_id), 1)

        with self.assertRaises(ApiError) as ctx:
            register_activity(_make_headers(self.session_a), self.published_activity_id)

        err = ctx.exception
        self.assertEqual(err.status, 409)
        self.assertIn("CONFLICT", err.code)
        self.assertEqual(err.code, ERROR_CONFLICT)
        # 数据库记录数不变，未新增重复行。
        self.assertEqual(self._count_registrations(self.published_activity_id), 1)

    def test_duplicate_registration_does_not_touch_other_activity(self) -> None:
        register_activity(_make_headers(self.session_a), self.published_activity_id)
        with self.assertRaises(ApiError):
            register_activity(_make_headers(self.session_a), self.published_activity_id)

        self.assertEqual(self._count_registrations(self.other_published_id), 0)


class RegistrationRejectionTests(RegistrationTestCase):
    def test_register_draft_activity_rejected(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            register_activity(_make_headers(self.session_a), self.draft_activity_id)

        err = ctx.exception
        self.assertEqual(err.status, 422)
        self.assertEqual(err.code, ERROR_VALIDATION)
        self.assertIn("activity_id", err.fields)
        self.assertEqual(self._count_registrations(), 0)

    def test_register_missing_activity_returns_not_found(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            register_activity(_make_headers(self.session_a), 999999)

        err = ctx.exception
        self.assertEqual(err.status, 404)
        self.assertEqual(err.code, ERROR_NOT_FOUND)
        self.assertEqual(self._count_registrations(), 0)

    def test_register_invalid_activity_id_returns_validation(self) -> None:
        for bad in ("abc", "", "-1", "1.5", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ApiError) as ctx:
                    register_activity(_make_headers(self.session_a), bad)
                self.assertEqual(ctx.exception.status, 422)
                self.assertEqual(ctx.exception.code, ERROR_VALIDATION)

    def test_register_requires_login(self) -> None:
        for headers in ({}, {"Cookie": "session_id=not-exist"}, None):
            with self.subTest(headers=headers):
                with self.assertRaises(ApiError) as ctx:
                    register_activity(headers, self.published_activity_id)
                self.assertEqual(ctx.exception.status, 401)
        self.assertEqual(self._count_registrations(), 0)

    def test_leader_cannot_register(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            register_activity(
                _make_headers(self.leader_session), self.published_activity_id
            )
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(self._count_registrations(), 0)

    def test_my_registrations_requires_student(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            list_my_registrations(_make_headers(self.leader_session))
        self.assertEqual(ctx.exception.status, 403)

    def test_published_list_requires_login(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            list_published_activities({})
        self.assertEqual(ctx.exception.status, 401)


class WriteLockTimeoutTests(RegistrationTestCase):
    """外部连接持有 BEGIN IMMEDIATE 写锁，报名应返回 503 且事务回滚。"""

    def test_register_returns_503_when_write_lock_held(self) -> None:
        blocker = db.get_conn()
        blocker.isolation_level = None
        try:
            blocker.execute("BEGIN IMMEDIATE")
            # 此时其它连接无法获得写锁。
            with self.assertRaises(ApiError) as ctx:
                register_activity(
                    _make_headers(self.session_a), self.published_activity_id
                )
            err = ctx.exception
            self.assertEqual(err.status, 503)
            self.assertEqual(err.code, ERROR_UNAVAILABLE)
            # 回滚后不留下任何报名记录。
            self.assertEqual(self._count_registrations(), 0)
        finally:
            if blocker.in_transaction:
                blocker.execute("ROLLBACK")
            blocker.close()

    def test_register_succeeds_after_lock_released(self) -> None:
        blocker = db.get_conn()
        blocker.isolation_level = None
        try:
            blocker.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ApiError) as ctx:
                register_activity(
                    _make_headers(self.session_a), self.published_activity_id
                )
            self.assertEqual(ctx.exception.status, 503)
            if blocker.in_transaction:
                blocker.execute("ROLLBACK")
        finally:
            blocker.close()

        # 锁释放后重试应成功。
        result = register_activity(
            _make_headers(self.session_a), self.published_activity_id
        )
        self.assertEqual(result["status"], "registered")
        self.assertEqual(self._count_registrations(self.published_activity_id), 1)


class SessionLookupTests(RegistrationTestCase):
    def test_load_session_returns_active_user(self) -> None:
        user = load_session(self.session_a)
        self.assertIsNotNone(user)
        assert user is not None
        self.assertEqual(user["user_id"], self.student_a_id)
        self.assertEqual(user["role"], "student")

    def test_load_session_rejects_unknown(self) -> None:
        self.assertIsNone(load_session("no-such-session"))


# ---- 辅助函数 ----

def _insert_user(
    conn: sqlite3.Connection, username: str, role: str, display_name: str, now_text: str
) -> int:
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, role, display_name, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (username, "pbkdf2$test$not-used$0000", role, display_name, now_text),
    )
    return int(cur.lastrowid)


def _insert_session(conn: sqlite3.Connection, user_id: int, now_text: str) -> str:
    import secrets

    session_id = secrets.token_hex(16)
    expires_at = _now_text(db.resolve_session_ttl_hours())
    conn.execute(
        "INSERT INTO sessions (session_id, user_id, created_at, expires_at) "
        "VALUES (?, ?, ?, ?)",
        (session_id, user_id, now_text, expires_at),
    )
    return session_id


def _insert_activity(
    conn: sqlite3.Connection,
    owner_id: int,
    title: str,
    status: str,
    now_text: str,
) -> int:
    cur = conn.execute(
        "INSERT INTO activities "
        "(owner_id, title, starts_at, location, description, status, "
        "created_at, updated_at, published_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            owner_id,
            title,
            "2026-05-01T09:00:00",
            "图书馆广场",
            f"{title} 说明",
            status,
            now_text,
            now_text,
            now_text if status == "published" else None,
        ),
    )
    return int(cur.lastrowid)


if __name__ == "__main__":
    unittest.main(verbosity=2)

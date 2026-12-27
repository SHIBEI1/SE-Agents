"""单元测试：密码哈希、starts_at 校验、校验链各分支与 Cookie 解析。

仅使用 Python 标准库 unittest 与临时 SQLite 数据库，不依赖外部服务。
测试入口同时支持 unittest 自动发现与 `python -m unittest`。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

# 保证从项目根目录导入被测模块。
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import db  # noqa: E402
import security  # noqa: E402
import validation  # noqa: E402


class PasswordHashTests(unittest.TestCase):
    """PBKDF2-HMAC-SHA256 随机盐哈希与校验。"""

    def test_hash_format_and_random_salt(self) -> None:
        first = security.hash_password("secret123")
        second = security.hash_password("secret123")
        parts = first.split("$")
        self.assertEqual(len(parts), 4)
        self.assertEqual(parts[0], security.PASSWORD_HASH_PREFIX)
        self.assertEqual(int(parts[1]), security.PBKDF2_ITERATIONS)
        # 随机盐使两次哈希不同。
        self.assertNotEqual(first, second)
        # 明文密码不得出现在哈希字符串中。
        self.assertNotIn("secret123", first)

    def test_verify_accepts_correct_and_rejects_wrong(self) -> None:
        stored = security.hash_password("secret123")
        self.assertTrue(security.verify_password("secret123", stored))
        self.assertFalse(security.verify_password("secret124", stored))
        self.assertFalse(security.verify_password("", stored))

    def test_verify_rejects_malformed_hash(self) -> None:
        self.assertFalse(security.verify_password("secret123", ""))
        self.assertFalse(security.verify_password("secret123", "plain-text"))
        self.assertFalse(security.verify_password("secret123", "pbkdf2_sha256$0$a$b"))
        self.assertFalse(security.verify_password("secret123", "md5$1$a$b"))
        self.assertFalse(security.verify_password("secret123", "pbkdf2_sha256$abc$a$b"))

    def test_hash_rejects_empty_password(self) -> None:
        with self.assertRaises(ValueError):
            security.hash_password("")
        with self.assertRaises(ValueError):
            security.hash_password(None)  # type: ignore[arg-type]


class CookieParseTests(unittest.TestCase):
    """单一 Cookie 解析函数与裸 session_id 提取。"""

    def test_parse_cookie_header_basic(self) -> None:
        parsed = security.parse_cookie_header("a=1; b=2; session_id=abc")
        self.assertEqual(parsed, {"a": "1", "b": "2", "session_id": "abc"})

    def test_parse_cookie_header_quoted_and_invalid(self) -> None:
        parsed = security.parse_cookie_header('x="quoted"; malformed; =empty; y=2')
        self.assertEqual(parsed["x"], "quoted")
        self.assertEqual(parsed["y"], "2")
        self.assertNotIn("", parsed)

    def test_parse_cookie_header_empty(self) -> None:
        self.assertEqual(security.parse_cookie_header(None), {})
        self.assertEqual(security.parse_cookie_header(""), {})
        self.assertEqual(security.parse_cookie_header("   "), {})

    def test_extract_session_id_keeps_first_and_trims(self) -> None:
        header = f"a=1; {security.SESSION_COOKIE_NAME}=  token1  ; {security.SESSION_COOKIE_NAME}=token2"
        self.assertEqual(security.extract_session_id(header), "token1")

    def test_extract_session_id_missing(self) -> None:
        self.assertIsNone(security.extract_session_id(None))
        self.assertIsNone(security.extract_session_id("a=1; b=2"))
        self.assertIsNone(security.extract_session_id(f"{security.SESSION_COOKIE_NAME}="))


class StartsAtValidationTests(unittest.TestCase):
    """starts_at ISO-8601 日期时间解析与纯日期拒绝。"""

    def test_accepts_iso_variants(self) -> None:
        cases = {
            "2026-05-01T09:00": "2026-05-01T09:00:00",
            "2026-05-01T09:00:00": "2026-05-01T09:00:00",
            "2026-05-01 09:30": "2026-05-01T09:30:00",
            "2026-05-01 09:30:15": "2026-05-01T09:30:15",
            " 2026-05-01T09:00 ": "2026-05-01T09:00:00",
        }
        for raw, expected in cases.items():
            normalized, error = validation.parse_starts_at(raw)
            self.assertIsNone(error, msg=f"输入 {raw!r} 不应报错")
            self.assertEqual(normalized, expected)
            self.assertTrue(validation.is_valid_starts_at(raw))

    def test_rejects_plain_date(self) -> None:
        normalized, error = validation.parse_starts_at("2026-05-01")
        self.assertIsNone(normalized)
        self.assertIsNotNone(error)
        self.assertFalse(validation.is_valid_starts_at("2026-05-01"))

    def test_rejects_empty_and_garbage(self) -> None:
        for raw in (None, "", "   ", "not-a-date", "2026-13-40T99:00"):
            normalized, error = validation.parse_starts_at(raw)
            self.assertIsNone(normalized, msg=f"输入 {raw!r} 应被拒绝")
            self.assertIsNotNone(error)

    def test_normalize_starts_at_helper(self) -> None:
        self.assertEqual(validation.normalize_starts_at("2026-05-01T09:00"), "2026-05-01T09:00:00")
        self.assertIsNone(validation.normalize_starts_at("2026-05-01"))


class ActivityPayloadValidationTests(unittest.TestCase):
    """活动创建/编辑请求体逐字段校验。"""

    def _valid_payload(self) -> dict[str, str]:
        return {
            "title": "招新开放日",
            "starts_at": "2026-05-01T09:00",
            "location": "体育馆",
            "description": "社团招新",
        }

    def test_valid_payload_cleaned(self) -> None:
        cleaned, fields = validation.validate_activity_payload(self._valid_payload())
        self.assertEqual(fields, {})
        self.assertEqual(cleaned["title"], "招新开放日")
        self.assertEqual(cleaned["starts_at"], "2026-05-01T09:00:00")
        self.assertEqual(cleaned["location"], "体育馆")
        self.assertEqual(cleaned["description"], "社团招新")

    def test_each_required_field_reports_error(self) -> None:
        payload = self._valid_payload()
        payload["title"] = "   "
        cleaned, fields = validation.validate_activity_payload(payload)
        self.assertIn("title", fields)
        self.assertNotIn("title", cleaned)
        self.assertIn("不能为空", fields["title"])

        payload = self._valid_payload()
        payload["location"] = None  # type: ignore[assignment]
        _, fields = validation.validate_activity_payload(payload)
        self.assertIn("location", fields)

        payload = self._valid_payload()
        payload["description"] = ""
        _, fields = validation.validate_activity_payload(payload)
        self.assertIn("description", fields)

    def test_plain_date_starts_at_reported(self) -> None:
        payload = self._valid_payload()
        payload["starts_at"] = "2026-05-01"
        cleaned, fields = validation.validate_activity_payload(payload)
        self.assertIn("starts_at", fields)
        self.assertNotIn("starts_at", cleaned)

    def test_overlong_field_reported(self) -> None:
        payload = self._valid_payload()
        payload["title"] = "x" * (validation.TITLE_MAX_LEN + 1)
        _, fields = validation.validate_activity_payload(payload)
        self.assertIn("title", fields)
        self.assertIn(str(validation.TITLE_MAX_LEN), fields["title"])

    def test_non_dict_body_reported(self) -> None:
        _, fields = validation.validate_activity_payload(["not", "object"])
        self.assertIn("_body", fields)

    def test_multiple_errors_collected_together(self) -> None:
        payload = {"title": "", "starts_at": "2026-05-01", "location": "", "description": ""}
        _, fields = validation.validate_activity_payload(payload)
        self.assertEqual(set(fields.keys()), {"title", "starts_at", "location", "description"})


class RegisterAndLoginValidationTests(unittest.TestCase):
    """注册/登录请求体校验与错误负载构造。"""

    def test_register_valid(self) -> None:
        cleaned, fields = validation.validate_register_payload(
            {
                "username": " student_demo ",
                "password": "pass1234",
                "role": "student",
                "display_name": "王同学",
            }
        )
        self.assertEqual(fields, {})
        self.assertEqual(cleaned["username"], "student_demo")
        self.assertEqual(cleaned["role"], "student")
        self.assertEqual(cleaned["display_name"], "王同学")

    def test_register_rejects_short_password_and_bad_role(self) -> None:
        _, fields = validation.validate_register_payload(
            {
                "username": "u1",
                "password": "123",
                "role": "teacher",
                "display_name": "某人",
            }
        )
        self.assertIn("password", fields)
        self.assertIn("role", fields)
        self.assertIn(str(validation.PASSWORD_MIN_LEN), fields["password"])

    def test_register_reports_missing_fields(self) -> None:
        _, fields = validation.validate_register_payload({})
        self.assertEqual(
            set(fields.keys()),
            {"username", "password", "role", "display_name"},
        )

    def test_login_missing_and_non_dict(self) -> None:
        _, fields = validation.validate_login_payload({"username": "u"})
        self.assertIn("password", fields)
        _, fields = validation.validate_login_payload(None)
        self.assertIn("_body", fields)

    def test_build_validation_error_payload(self) -> None:
        payload = validation.build_validation_error({"title": "活动名称不能为空"})
        self.assertEqual(payload["code"], "422 VALIDATION_ERROR")
        self.assertEqual(payload["fields"]["title"], "活动名称不能为空")
        # 错误负载不含外层 ok 包装，由路由层统一包装。
        self.assertNotIn("ok", payload)

    def test_merge_and_filter_helpers(self) -> None:
        merged = validation.merge_errors({"a": "x"}, {"a": "y", "b": "z"})
        self.assertEqual(merged, {"a": "y", "b": "z"})
        filtered = validation.filter_allowed_keys(
            {"title": "t", "role": "admin", "hack": 1}, ["title"]
        )
        self.assertEqual(filtered, {"title": "t"})


class ActivityIdParsingTests(unittest.TestCase):
    """路径参数活动 id 必须为纯数字正整数。"""

    def test_accepts_positive_digits(self) -> None:
        self.assertEqual(validation.parse_activity_id("12"), 12)
        self.assertEqual(validation.parse_activity_id(12), 12)

    def test_rejects_invalid_values(self) -> None:
        for raw in ("0", "-1", "abc", "1.5", "", None, True, "1/2"):
            self.assertIsNone(validation.parse_activity_id(raw), msg=f"输入 {raw!r} 应被拒绝")


class SessionVerifyChainTests(unittest.TestCase):
    """会话校验链分支：会话校验、角色校验、owner 校验与业务规则校验。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "test.db")
        db.init_db(self.db_path)
        self._insert_users()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _insert_users(self) -> None:
        with db.write_transaction(self.db_path) as conn:
            for username, role in (
                ("stu1", "student"),
                ("leader1", "club_leader"),
                ("leader2", "club_leader"),
                ("admin1", "admin"),
            ):
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, display_name, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (username, security.hash_password("pass1234"), role, username, "2026-01-01T00:00:00"),
                )

    def _user_id(self, username: str) -> int:
        import auth_service  # 局部导入，避免未使用模块影响导入顺序

        user = auth_service._find_by_username(username, self.db_path)
        self.assertIsNotNone(user)
        return int(user["id"])

    def test_require_session_ok_and_none(self) -> None:
        import auth_service
        import session

        uid = self._user_id("stu1")
        session_id = session.create_session(uid, self.db_path)
        user = auth_service.require_session(f"{security.SESSION_COOKIE_NAME}={session_id}", self.db_path)
        self.assertEqual(user["username"], "stu1")
        self.assertEqual(user["role"], "student")

        with self.assertRaises(auth_service.UnauthenticatedError):
            auth_service.require_session(None, self.db_path)
        with self.assertRaises(auth_service.UnauthenticatedError):
            auth_service.require_session(f"{security.SESSION_COOKIE_NAME}=unknown", self.db_path)

    def test_require_session_role_chain(self) -> None:
        import auth_service
        import session

        leader_session = session.create_session(self._user_id("leader1"), self.db_path)
        cookie = f"{security.SESSION_COOKIE_NAME}={leader_session}"

        # 未登录 → 401。
        with self.assertRaises(auth_service.UnauthenticatedError):
            auth_service.require_session_role(None, (">club_leader",), self.db_path)

        # 角色不符 → 403。
        with self.assertRaises(auth_service.ForbiddenError):
            auth_service.require_session_role(cookie, (auth_service.ROLE_ADMIN,), self.db_path)

        # 角色满足 → 返回用户。
        user = auth_service.require_session_role(
            cookie, (auth_service.ROLE_CLUB_LEADER,), self.db_path
        )
        self.assertEqual(user["username"], "leader1")

    def test_owner_check_and_business_rule_in_activity_service(self) -> None:
        import activity_service
        import auth_service
        import session

        owner_id = self._user_id("leader1")
        other_id = self._user_id("leader2")
        student_id = self._user_id("stu1")
        owner = auth_service._user_public_by_id(owner_id, self.db_path) if hasattr(
            auth_service, "_user_public_by_id"
        ) else self._fetch_user(owner_id)
        other = self._fetch_user(other_id)
        student = self._fetch_user(student_id)

        created = activity_service.create_activity(
            owner,
            {
                "title": "招新开放日",
                "starts_at": "2026-05-01T09:00",
                "location": "体育馆",
                "description": "社团招新",
            },
            self.db_path,
        )
        activity_id = int(created["id"])

        # 非 owner 负责人编辑 → 403 且数据不变。
        with self.assertRaises(activity_service.ForbiddenError):
            activity_service.update_activity(
                other,
                activity_id,
                {
                    "title": "被篡改",
                    "starts_at": "2026-05-02T09:00",
                    "location": "别处",
                    "description": "篡改",
                },
                self.db_path,
            )
        after = self._fetch_activity_row(activity_id)
        self.assertEqual(after["title"], "招新开放日")

        # 学生调用活动创建 → 403。
        with self.assertRaises(activity_service.ForbiddenError):
            activity_service.create_activity(
                student,
                {
                    "title": "学生越权",
                    "starts_at": "2026-05-01T09:00",
                    "location": "体育馆",
                    "description": "越权",
                },
                self.db_path,
            )

        # 不存在的活动 → 404。
        with self.assertRaises(activity_service.NotFoundError):
            activity_service.publish_activity(owner, 999999, self.db_path)

        # 业务规则：非法 starts_at → 422 且不落库。
        with self.assertRaises(activity_service.ValidationError):
            activity_service.create_activity(
                owner,
                {
                    "title": "坏时间",
                    "starts_at": "2026-05-01",
                    "location": "体育馆",
                    "description": "纯日期",
                },
                self.db_path,
            )
        count = db.query_one(
            "SELECT COUNT(*) AS c FROM activities WHERE title = ?", ("坏时间",), self.db_path
        )["c"]
        self.assertEqual(int(count), 0)

        # 发布后状态变为 published。
        published = activity_service.publish_activity(owner, activity_id, self.db_path)
        self.assertEqual(published["status"], "published")
        self.assertIsNotNone(published["published_at"])

    def _fetch_user(self, user_id: int) -> dict:
        row = db.query_one(
            "SELECT id, username, role, display_name FROM users WHERE id = ?",
            (user_id,),
            self.db_path,
        )
        assert row is not None
        return {
            "id": int(row["id"]),
            "user_id": int(row["id"]),
            "username": row["username"],
            "role": row["role"],
            "display_name": row["display_name"],
        }

    def _fetch_activity_row(self, activity_id: int) -> dict:
        row = db.query_one(
            "SELECT id, title, status FROM activities WHERE id = ?",
            (activity_id,),
            self.db_path,
        )
        assert row is not None
        return {"id": int(row["id"]), "title": row["title"], "status": row["status"]}


class SessionTtlTests(unittest.TestCase):
    """会话过期拒绝与退出删除。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "test.db")
        db.init_db(self.db_path)
        with db.write_transaction(self.db_path) as conn:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, display_name, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("stu1", security.hash_password("pass1234"), "student", "学生一", "2026-01-01T00:00:00"),
            )
        row = db.query_one("SELECT id FROM users WHERE username = ?", ("stu1",), self.db_path)
        assert row is not None
        self.user_id = int(row["id"])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_expired_session_rejected(self) -> None:
        import session

        session_id = session.create_session(self.user_id, self.db_path)
        with db.write_transaction(self.db_path) as conn:
            conn.execute(
                "UPDATE sessions SET expires_at = ? WHERE session_id = ?",
                ("2000-01-01T00:00:00", session_id),
            )
        self.assertIsNone(session.get_session_user(session_id, self.db_path))
        # 过期会话应被删除。
        remaining = db.query_one(
            "SELECT COUNT(*) AS c FROM sessions WHERE session_id = ?",
            (session_id,),
            self.db_path,
        )["c"]
        self.assertEqual(int(remaining), 0)

    def test_delete_session_removes_row(self) -> None:
        import session

        session_id = session.create_session(self.user_id, self.db_path)
        self.assertIsNotNone(session.get_session_user(session_id, self.db_path))
        session.delete_session(session_id, self.db_path)
        self.assertIsNone(session.get_session_user(session_id, self.db_path))

    def test_build_session_cookie_flags(self) -> None:
        import session

        cookie = session.build_session_cookie("abc")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        clear = session.build_clear_session_cookie()
        self.assertIn("Max-Age=0", clear)


if __name__ == "__main__":
    unittest.main()

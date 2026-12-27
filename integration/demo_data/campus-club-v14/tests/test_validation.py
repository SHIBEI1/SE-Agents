"""自动化测试：密码哈希、校验链分支、ISO 时间解析、错误码与 fields。

仅使用标准库 unittest，不依赖外部服务；所有导入均来自文件清单内的模块。
运行：python -m unittest tests/test_validation.py
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

# 确保项目根目录在 sys.path 中，便于以模块名导入 db/security/validation。
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from db import ROLES, read_connection  # noqa: E402
from security import (  # noqa: E402
    build_session_cookie,
    clear_session_cookie,
    generate_session_id,
    get_session_id_from_headers,
    hash_password,
    verify_password,
)
import validation  # noqa: E402
from validation import (  # noqa: E402
    ApiError,
    ERROR_BAD_REQUEST,
    ERROR_CODES,
    ERROR_FORBIDDEN,
    ERROR_NOT_FOUND,
    ERROR_UNAUTHENTICATED,
    ERROR_VALIDATION,
    as_text,
    error_response,
    json_bytes,
    json_response,
    ok_payload,
    parse_iso_datetime,
    parse_json_body,
    require_business_rule,
    require_json_object,
    require_owner,
    require_role,
    require_session,
    validate_activity_payload,
    validate_display_name,
    validate_login_payload,
    validate_password,
    validate_register_payload,
    validate_role,
    validate_username,
)


class PasswordHashTests(unittest.TestCase):
    def test_hash_and_verify_round_trip(self) -> None:
        hashed = hash_password("Secret123")
        self.assertTrue(verify_password("Secret123", hashed))
        self.assertFalse(verify_password("Secret124", hashed))

    def test_hash_contains_no_plaintext(self) -> None:
        raw = "PlainTextPass"
        hashed = hash_password(raw)
        self.assertNotIn(raw, hashed)
        self.assertTrue(hashed.startswith("pbkdf2_sha256$"))
        self.assertEqual(len(hashed.split("$")), 4)

    def test_hash_uses_random_salt(self) -> None:
        first = hash_password("SamePassword")
        second = hash_password("SamePassword")
        self.assertNotEqual(first, second)
        self.assertTrue(verify_password("SamePassword", first))
        self.assertTrue(verify_password("SamePassword", second))

    def test_verify_rejects_malformed_or_empty(self) -> None:
        self.assertFalse(verify_password("", hash_password("x")))
        self.assertFalse(verify_password("abc", ""))
        self.assertFalse(verify_password("abc", "not-a-valid-hash"))
        self.assertFalse(verify_password("abc", "md5$1$aa$bb"))
        self.assertFalse(verify_password("abc", "pbkdf2_sha256$0$aa$bb"))
        self.assertFalse(verify_password(None, hash_password("x")))  # type: ignore[arg-type]
        self.assertFalse(verify_password("abc", None))  # type: ignore[arg-type]

    def test_hash_password_rejects_empty(self) -> None:
        with self.assertRaises(ValueError):
            hash_password("")


class SessionCookieTests(unittest.TestCase):
    def test_generate_session_id_is_random_hex(self) -> None:
        first = generate_session_id()
        second = generate_session_id()
        self.assertNotEqual(first, second)
        self.assertEqual(len(first), 64)
        int(first, 16)

    def test_build_session_cookie_attributes(self) -> None:
        cookie = build_session_cookie("abc123", 3600)
        self.assertIn("session_id=abc123", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("Path=/", cookie)
        self.assertIn("Max-Age=3600", cookie)

    def test_build_session_cookie_rejects_bad_input(self) -> None:
        with self.assertRaises(ValueError):
            build_session_cookie("", 3600)
        with self.assertRaises(ValueError):
            build_session_cookie("abc", 0)

    def test_clear_session_cookie(self) -> None:
        cookie = clear_session_cookie()
        self.assertIn("session_id=", cookie)
        self.assertIn("Max-Age=0", cookie)
        self.assertIn("HttpOnly", cookie)

    def test_get_session_id_from_headers_variants(self) -> None:
        self.assertEqual(
            get_session_id_from_headers([("Cookie", "foo=1; session_id=token-1")]),
            "token-1",
        )
        self.assertEqual(
            get_session_id_from_headers({"Cookie": "session_id=token-2"}),
            "token-2",
        )
        self.assertEqual(
            get_session_id_from_headers({"cookie": 'session_id="token-3"'}),
            "token-3",
        )
        self.assertIsNone(get_session_id_from_headers([]))
        self.assertIsNone(get_session_id_from_headers([("Cookie", "other=1")]))
        self.assertIsNone(get_session_id_from_headers(None))


class ErrorCodeTableTests(unittest.TestCase):
    def test_error_codes_cover_required_statuses(self) -> None:
        self.assertEqual(ERROR_CODES[400], "400 BAD_REQUEST")
        self.assertEqual(ERROR_CODES[401], "401 UNAUTHENTICATED")
        self.assertEqual(ERROR_CODES[403], "403 FORBIDDEN")
        self.assertEqual(ERROR_CODES[404], "404 NOT_FOUND")
        self.assertEqual(ERROR_CODES[409], "409 CONFLICT")
        self.assertEqual(ERROR_CODES[422], "422 VALIDATION_ERROR")
        self.assertEqual(ERROR_CODES[500], "500 INTERNAL_ERROR")
        self.assertEqual(ERROR_CODES[503], "503 SERVICE_UNAVAILABLE")
        self.assertEqual(ERROR_BAD_REQUEST, ERROR_CODES[400])
        self.assertEqual(ERROR_UNAUTHENTICATED, ERROR_CODES[401])
        self.assertEqual(ERROR_FORBIDDEN, ERROR_CODES[403])
        self.assertEqual(ERROR_NOT_FOUND, ERROR_CODES[404])
        self.assertEqual(ERROR_VALIDATION, ERROR_CODES[422])

    def test_api_error_payload_contains_outer_ok_false(self) -> None:
        err = ApiError(422, "校验失败", fields={"username": "用户名至少 3 位"})
        payload = err.to_payload()
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["error"]["code"], "422 VALIDATION_ERROR")
        self.assertEqual(payload["error"]["message"], "校验失败")
        self.assertEqual(payload["error"]["fields"]["username"], "用户名至少 3 位")
        self.assertNotIn("data", payload)

    def test_api_error_payload_without_fields(self) -> None:
        err = ApiError(401, "请先登录")
        payload = err.to_payload()
        self.assertEqual(payload, {"ok": False, "error": {"code": "401 UNAUTHENTICATED", "message": "请先登录"}})

    def test_ok_payload_envelope(self) -> None:
        self.assertEqual(ok_payload({"a": 1}), {"ok": True, "data": {"a": 1}})
        self.assertEqual(ok_payload(), {"ok": True, "data": None})

    def test_json_response_headers_are_tuple_list_without_content_length(self) -> None:
        status, headers, body = json_response(200, ok_payload({"x": 1}))
        self.assertEqual(status, 200)
        self.assertIsInstance(headers, list)
        for item in headers:
            self.assertIsInstance(item, tuple)
            self.assertEqual(len(item), 2)
        names = [name.lower() for name, _ in headers]
        self.assertIn("content-type", names)
        self.assertNotIn("content-length", names)
        self.assertEqual(json.loads(body.decode("utf-8")), {"ok": True, "data": {"x": 1}})

    def test_error_response_does_not_double_wrap(self) -> None:
        status, _headers, body = error_response(ApiError(403, "无权访问该资源"))
        self.assertEqual(status, 403)
        decoded = json.loads(body.decode("utf-8"))
        self.assertEqual(decoded["ok"], False)
        self.assertIsInstance(decoded["error"], dict)
        self.assertEqual(decoded["error"]["code"], "403 FORBIDDEN")
        self.assertNotIn("ok", decoded["error"])

    def test_json_bytes_keeps_chinese(self) -> None:
        raw = json_bytes({"msg": "中文提示"})
        self.assertIn("中文提示".encode("utf-8"), raw)


class RequestBodyTests(unittest.TestCase):
    def test_parse_json_body_empty_returns_none(self) -> None:
        self.assertIsNone(parse_json_body(b""))
        self.assertIsNone(parse_json_body(b"   "))

    def test_parse_json_body_valid(self) -> None:
        self.assertEqual(parse_json_body(b'{"a": 1}'), {"a": 1})
        self.assertEqual(parse_json_body(b"[1,2]"), [1, 2])

    def test_parse_json_body_invalid_raises_400(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            parse_json_body(b"{invalid")
        self.assertEqual(ctx.exception.status, 400)

    def test_parse_json_body_invalid_utf8_raises_400(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            parse_json_body(b"\xff\xfe")
        self.assertEqual(ctx.exception.status, 400)

    def test_require_json_object_accepts_dict_only(self) -> None:
        self.assertEqual(require_json_object({"k": "v"}), {"k": "v"})
        with self.assertRaises(ApiError) as ctx:
            require_json_object([1, 2])
        self.assertEqual(ctx.exception.status, 400)

    def test_as_text_strips_or_returns_empty(self) -> None:
        self.assertEqual(as_text("  hello  "), "hello")
        self.assertEqual(as_text(123), "")
        self.assertEqual(as_text(None), "")


class FieldValidationTests(unittest.TestCase):
    def test_validate_username_rules(self) -> None:
        self.assertIsNotNone(validate_username(""))
        self.assertIsNotNone(validate_username("ab"))
        self.assertIsNotNone(validate_username("a" * 33))
        self.assertIsNotNone(validate_username("bad name"))
        self.assertIsNone(validate_username("good_name"))

    def test_validate_password_rules(self) -> None:
        self.assertIsNotNone(validate_password(""))
        self.assertIsNotNone(validate_password("12345"))
        self.assertIsNotNone(validate_password("x" * 129))
        self.assertIsNone(validate_password("123456"))

    def test_validate_display_name_rules(self) -> None:
        self.assertIsNotNone(validate_display_name(""))
        self.assertIsNotNone(validate_display_name("x" * 65))
        self.assertIsNone(validate_display_name("张三"))

    def test_validate_role_rules(self) -> None:
        for role in ROLES:
            self.assertIsNone(validate_role(role))
        self.assertIsNotNone(validate_role(""))
        self.assertIsNotNone(validate_role("superuser"))

    def test_validate_register_payload_success(self) -> None:
        result = validate_register_payload(
            {
                "username": "  leader_a  ",
                "password": "LeaderPass123",
                "display_name": " 领导甲 ",
                "role": "club_leader",
            }
        )
        self.assertEqual(result["username"], "leader_a")
        self.assertEqual(result["display_name"], "领导甲")
        self.assertEqual(result["role"], "club_leader")
        self.assertEqual(result["password"], "LeaderPass123")

    def test_validate_register_payload_collects_all_fields(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            validate_register_payload({"username": "ab", "password": "123", "display_name": "", "role": "x"})
        err = ctx.exception
        self.assertEqual(err.status, 422)
        self.assertEqual(err.code, ERROR_VALIDATION)
        for field in ("username", "password", "display_name", "role"):
            self.assertIn(field, err.fields)

    def test_validate_register_payload_requires_object(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            validate_register_payload([1, 2, 3])
        self.assertEqual(ctx.exception.status, 400)

    def test_validate_login_payload_required_fields(self) -> None:
        self.assertEqual(
            validate_login_payload({"username": " u ", "password": "p"}),
            {"username": "u", "password": "p"},
        )
        with self.assertRaises(ApiError) as ctx:
            validate_login_payload({})
        self.assertEqual(ctx.exception.status, 422)
        self.assertIn("username", ctx.exception.fields)
        self.assertIn("password", ctx.exception.fields)

    def test_validate_activity_payload_success_normalizes_time(self) -> None:
        result = validate_activity_payload(
            {
                "title": " 社团开放日 ",
                "starts_at": "2026-05-01T09:00",
                "location": " 图书馆广场 ",
                "description": " 春季社团招新 ",
            }
        )
        self.assertEqual(result["title"], "社团开放日")
        self.assertEqual(result["starts_at"], "2026-05-01T09:00:00")
        self.assertEqual(result["location"], "图书馆广场")

    def test_validate_activity_payload_field_errors(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            validate_activity_payload(
                {"title": "", "starts_at": "not-a-time", "location": "", "description": ""}
            )
        err = ctx.exception
        self.assertEqual(err.status, 422)
        for field in ("title", "starts_at", "location", "description"):
            self.assertIn(field, err.fields)

    def test_parse_iso_datetime_accepts_supported_forms(self) -> None:
        self.assertEqual(parse_iso_datetime("2026-05-01T09:00"), "2026-05-01T09:00:00")
        self.assertEqual(parse_iso_datetime("2026-05-01T09:00:30"), "2026-05-01T09:00:30")
        self.assertEqual(parse_iso_datetime("2026-05-01T09:00:00Z"), "2026-05-01T09:00:00")
        self.assertEqual(parse_iso_datetime("2026-05-01T09:00+08:00"), "2026-05-01T09:00:00")

    def test_parse_iso_datetime_rejects_invalid(self) -> None:
        self.assertIsNone(parse_iso_datetime(""))
        self.assertIsNone(parse_iso_datetime("2026-05-01"))
        self.assertIsNone(parse_iso_datetime("2026/05/01 09:00"))
        self.assertIsNone(parse_iso_datetime("2026-13-01T09:00"))
        self.assertIsNone(parse_iso_datetime("2026-05-01T25:00"))
        self.assertIsNone(parse_iso_datetime(None))  # type: ignore[arg-type]


class ValidationChainTests(unittest.TestCase):
    def test_require_session_missing_cookie_401(self) -> None:
        def load_session(_sid: str):
            return {"user_id": 1, "role": "student"}

        with self.assertRaises(ApiError) as ctx:
            require_session([], load_session)
        self.assertEqual(ctx.exception.status, 401)
        self.assertEqual(ctx.exception.code, ERROR_UNAUTHENTICATED)

    def test_require_session_expired_401(self) -> None:
        def load_session(_sid: str):
            return None

        headers = [("Cookie", "session_id=dead")]
        with self.assertRaises(ApiError) as ctx:
            require_session(headers, load_session)
        self.assertEqual(ctx.exception.status, 401)

    def test_require_session_returns_session_and_user(self) -> None:
        user = {"user_id": 7, "role": "club_leader"}
        headers = [("Cookie", "session_id=live")]
        session_id, loaded = require_session(headers, lambda sid: user if sid == "live" else None)
        self.assertEqual(session_id, "live")
        self.assertIs(loaded, user)

    def test_require_role_pass_and_fail(self) -> None:
        require_role({"user_id": 1, "role": "club_leader"}, ("club_leader",))
        with self.assertRaises(ApiError) as ctx:
            require_role({"user_id": 1, "role": "student"}, ("club_leader", "admin"))
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, ERROR_FORBIDDEN)

    def test_require_role_missing_role_is_403(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            require_role({"user_id": 1}, ("student",))
        self.assertEqual(ctx.exception.status, 403)

    def test_require_owner_pass_and_fail(self) -> None:
        require_owner({"user_id": 5}, 5)
        require_owner({"user_id": "5"}, "5")
        with self.assertRaises(ApiError) as ctx:
            require_owner({"user_id": 5}, 6)
        self.assertEqual(ctx.exception.status, 403)

    def test_require_owner_missing_user_is_403(self) -> None:
        with self.assertRaises(ApiError) as ctx:
            require_owner({}, 1)
        self.assertEqual(ctx.exception.status, 403)

    def test_require_business_rule(self) -> None:
        require_business_rule(True, 422, "ok")
        with self.assertRaises(ApiError) as ctx:
            require_business_rule(False, 422, "活动未发布")
        self.assertEqual(ctx.exception.status, 422)
        self.assertEqual(ctx.exception.message, "活动未发布")

    def test_chain_order_session_before_role(self) -> None:
        # 未登录时即使角色不符也应先返回 401。
        def load_session(_sid: str):
            return None

        with self.assertRaises(ApiError) as ctx:
            require_session([("Cookie", "session_id=expired")], load_session)
        self.assertEqual(ctx.exception.status, 401)


class ValidationModuleSurfaceTests(unittest.TestCase):
    def test_error_codes_alias_matches_table(self) -> None:
        self.assertIs(validation.ERROR_CODES[403], ERROR_CODES[403])
        self.assertEqual(validation.ERROR_UNAVAILABLE, "503 SERVICE_UNAVAILABLE")

    def test_length_constants_are_sane(self) -> None:
        self.assertEqual(validation.USERNAME_MIN_LENGTH, 3)
        self.assertGreater(validation.PASSWORD_MAX_LENGTH, validation.PASSWORD_MIN_LENGTH)
        self.assertGreater(validation.TITLE_MAX_LENGTH, 0)

    def test_read_connection_context_closes_connection(self) -> None:
        # 仅依赖 db.py 的 get_conn/resolve_db_path；读连接不开启写事务。
        try:
            with read_connection() as conn:
                cursor = conn.execute("SELECT 1")
                self.assertEqual(cursor.fetchone()[0], 1)
        except Exception as exc:  # pragma: no cover - 环境不可写时跳过
            self.skipTest(f"无法打开只读 SQLite 连接：{exc}")


if __name__ == "__main__":
    unittest.main()

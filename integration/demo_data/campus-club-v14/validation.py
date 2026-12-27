"""字段校验、ISO-8601 时间解析与统一响应/错误码构造。

本模块职责：
- 错误码常量表（唯一来源，测试与路由层统一引用）。
- ApiError：携带 code / message / fields，to_payload() 已包含外层
  {"ok": False, "error": {...}}，路由层直接序列化即可，禁止再次包装。
- ok_payload(data) / json_response(status, payload) 统一成功响应。
- 会话 → 角色 → owner → 业务规则的校验链辅助函数。
- 字段校验：注册、登录、活动表单与 ISO-8601 时间解析。

不导入 any 路由模块，仅依赖 db.py 与 security.py 的公开函数。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Callable, Iterable, Optional

from db import ROLES, read_connection  # noqa: F401  (read_connection 供调用方按需复用)
from security import get_session_id_from_headers

# ---------------------------------------------------------------------------
# 错误码常量表：所有错误构造与断言必须引用这里，禁止散落字符串字面量。
# ---------------------------------------------------------------------------
ERROR_CODES = {
    400: "400 BAD_REQUEST",
    401: "401 UNAUTHENTICATED",
    403: "403 FORBIDDEN",
    404: "404 NOT_FOUND",
    409: "409 CONFLICT",
    422: "422 VALIDATION_ERROR",
    500: "500 INTERNAL_ERROR",
    503: "503 SERVICE_UNAVAILABLE",
}

ERROR_BAD_REQUEST = ERROR_CODES[400]
ERROR_UNAUTHENTICATED = ERROR_CODES[401]
ERROR_FORBIDDEN = ERROR_CODES[403]
ERROR_NOT_FOUND = ERROR_CODES[404]
ERROR_CONFLICT = ERROR_CODES[409]
ERROR_VALIDATION = ERROR_CODES[422]
ERROR_INTERNAL = ERROR_CODES[500]
ERROR_UNAVAILABLE = ERROR_CODES[503]

# 输入长度与格式约束：前端 placeholder 提示文案需与本表一致。
USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 32
PASSWORD_MIN_LENGTH = 6
PASSWORD_MAX_LENGTH = 128
DISPLAY_NAME_MAX_LENGTH = 64
TITLE_MAX_LENGTH = 120
LOCATION_MAX_LENGTH = 120
DESCRIPTION_MAX_LENGTH = 2000

# ISO-8601 时间格式：接受 2026-05-01T09:00 或 2026-05-01T09:00:00（可带时区偏移）。
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:?\d{2}|Z)?$"
)


# ---------------------------------------------------------------------------
# 统一响应与错误对象
# ---------------------------------------------------------------------------
class ApiError(Exception):
    """业务错误：携带 HTTP 状态码、错误码、消息与可选字段级错误。

    to_payload() 返回完整外层结构 {"ok": False, "error": {...}}，
    路由层必须直接 json.dumps(err.to_payload())，不得重复包装。
    """

    def __init__(
        self,
        status: int,
        message: str,
        fields: Optional[dict[str, str]] = None,
        code: Optional[str] = None,
    ) -> None:
        self.status = int(status)
        self.code = code or ERROR_CODES.get(self.status, ERROR_CODES[500])
        self.message = str(message)
        self.fields = dict(fields) if fields else {}
        super().__init__(f"{self.status} {self.message}")

    def to_payload(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.fields:
            error["fields"] = self.fields
        return {"ok": False, "error": error}


def ok_payload(data: Any = None) -> dict[str, Any]:
    """构造成功响应体：{"ok": True, "data": ...}。"""
    return {"ok": True, "data": data}


def json_bytes(payload: dict[str, Any]) -> bytes:
    """统一 JSON 序列化，确保中文可读且不被 ASCII 转义。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def json_response(status: int, payload: dict[str, Any]) -> tuple[int, list[tuple[str, str]], bytes]:
    """构造 JSON 响应三元组：(status, headers, body)。

    headers 统一为 [(name, value), ...] 二元组列表；Content-Length 由入口统一补写，
    这里仅声明 Content-Type，避免重复 Content-Length。
    """
    return (
        int(status),
        [("Content-Type", "application/json; charset=utf-8")],
        json_bytes(payload),
    )


def error_response(err: ApiError) -> tuple[int, list[tuple[str, str]], bytes]:
    """由 ApiError 生成统一错误响应三元组（不再二次包装）。"""
    return json_response(err.status, err.to_payload())


# ---------------------------------------------------------------------------
# 请求体解析
# ---------------------------------------------------------------------------
def parse_json_body(raw: bytes) -> Any:
    """解析 JSON 请求体；为空返回 None，非法 JSON 抛 400。"""
    if not raw:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ApiError(400, "请求体不是合法的 UTF-8 文本") from exc
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ApiError(400, "请求体不是合法的 JSON") from exc


def require_json_object(body: Any) -> dict[str, Any]:
    """确保请求体是 JSON 对象；数组/标量/空值均按 400 拒绝。"""
    if isinstance(body, dict):
        return body
    raise ApiError(400, "请求体必须是 JSON 对象")


def as_text(value: Any) -> str:
    """将字段值规整为去空白字符串；非字符串类型返回空串（交由校验报错）。"""
    if isinstance(value, str):
        return value.strip()
    return ""


# ---------------------------------------------------------------------------
# 字段校验
# ---------------------------------------------------------------------------
def _collect(errors: dict[str, str], field: str, message: str) -> None:
    if field not in errors:
        errors[field] = message


def validate_username(username: str) -> Optional[str]:
    """返回错误消息；合法返回 None。"""
    if not username:
        return "用户名为必填项"
    if len(username) < USERNAME_MIN_LENGTH:
        return f"用户名至少 {USERNAME_MIN_LENGTH} 位"
    if len(username) > USERNAME_MAX_LENGTH:
        return f"用户名最多 {USERNAME_MAX_LENGTH} 位"
    if any(ch.isspace() for ch in username):
        return "用户名不能包含空白字符"
    return None


def validate_password(password: str) -> Optional[str]:
    if not password:
        return "密码为必填项"
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"密码至少 {PASSWORD_MIN_LENGTH} 位"
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"密码最多 {PASSWORD_MAX_LENGTH} 位"
    return None


def validate_display_name(display_name: str) -> Optional[str]:
    if not display_name:
        return "显示姓名为必填项"
    if len(display_name) > DISPLAY_NAME_MAX_LENGTH:
        return f"显示姓名最多 {DISPLAY_NAME_MAX_LENGTH} 位"
    return None


def validate_role(role: str) -> Optional[str]:
    if not role:
        return "角色为必填项"
    if role not in ROLES:
        return "角色必须是 student、club_leader 或 admin"
    return None


def validate_register_payload(body: Any) -> dict[str, str]:
    """校验注册表单，返回规整后的字段字典；不合法抛 422 并附 fields。"""
    data = require_json_object(body)
    username = as_text(data.get("username"))
    password = data.get("password") if isinstance(data.get("password"), str) else ""
    display_name = as_text(data.get("display_name"))
    role = as_text(data.get("role"))

    errors: dict[str, str] = {}
    username_err = validate_username(username)
    if username_err:
        _collect(errors, "username", username_err)
    password_err = validate_password(password)
    if password_err:
        _collect(errors, "password", password_err)
    display_err = validate_display_name(display_name)
    if display_err:
        _collect(errors, "display_name", display_err)
    role_err = validate_role(role)
    if role_err:
        _collect(errors, "role", role_err)
    if errors:
        raise ApiError(422, "注册信息校验失败", fields=errors)
    return {
        "username": username,
        "password": password,
        "display_name": display_name,
        "role": role,
    }


def validate_login_payload(body: Any) -> dict[str, str]:
    """校验登录表单；凭据错误由服务层判定为 401，这里只做必填校验。"""
    data = require_json_object(body)
    username = as_text(data.get("username"))
    password = data.get("password") if isinstance(data.get("password"), str) else ""

    errors: dict[str, str] = {}
    if not username:
        _collect(errors, "username", "用户名为必填项")
    if not password:
        _collect(errors, "password", "密码为必填项")
    if errors:
        raise ApiError(422, "登录信息校验失败", fields=errors)
    return {"username": username, "password": password}


def parse_iso_datetime(value: str) -> Optional[str]:
    """解析 ISO-8601 时间文本，返回规范化 ``YYYY-MM-DDTHH:MM:SS``；无法解析返回 None。

    接受 ``2026-05-01T09:00``、``2026-05-01T09:00:00``，以及带时区偏移/Z 的形式。
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not _ISO_DATETIME_RE.match(text):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    # 统一输出为无时区偏移的本地文本，便于排序与展示。
    return parsed.strftime("%Y-%m-%dT%H:%M:%S")


def validate_activity_payload(body: Any) -> dict[str, str]:
    """校验活动创建/编辑表单，返回规整字段；失败抛 422 并附 fields。"""
    data = require_json_object(body)
    title = as_text(data.get("title"))
    starts_at_raw = as_text(data.get("starts_at"))
    location = as_text(data.get("location"))
    description = as_text(data.get("description"))

    errors: dict[str, str] = {}
    if not title:
        _collect(errors, "title", "活动名称为必填项")
    elif len(title) > TITLE_MAX_LENGTH:
        _collect(errors, "title", f"活动名称最多 {TITLE_MAX_LENGTH} 位")

    if not starts_at_raw:
        _collect(errors, "starts_at", "活动时间为必填项")
    else:
        starts_at = parse_iso_datetime(starts_at_raw)
        if starts_at is None:
            _collect(errors, "starts_at", "时间格式应为 YYYY-MM-DDTHH:MM") 

    if not location:
        _collect(errors, "location", "活动地点为必填项")
    elif len(location) > LOCATION_MAX_LENGTH:
        _collect(errors, "location", f"活动地点最多 {LOCATION_MAX_LENGTH} 位")

    if not description:
        _collect(errors, "description", "活动说明为必填项")
    elif len(description) > DESCRIPTION_MAX_LENGTH:
        _collect(errors, "description", f"活动说明最多 {DESCRIPTION_MAX_LENGTH} 位")

    if errors:
        raise ApiError(422, "活动信息校验失败", fields=errors)

    return {
        "title": title,
        "starts_at": parse_iso_datetime(starts_at_raw) or starts_at_raw,
        "location": location,
        "description": description,
    }


# ---------------------------------------------------------------------------
# 校验链辅助：会话 → 角色 → owner → 业务规则
# ---------------------------------------------------------------------------
def get_session_id(headers: object) -> Optional[str]:
    """从请求头提取裸 session_id；缺失返回 None。"""
    return get_session_id_from_headers(headers)


def require_session(
    headers: object,
    load_session: Callable[[str], Optional[dict[str, Any]]],
) -> list[Any]:
    """校验链第 1 步：会话校验。

    load_session 由服务层提供：接收裸 session_id 字符串，返回用户字典或 None。
    返回 [session_id, user]；未登录或会话过期抛 401。
    """
    session_id = get_session_id(headers)
    if not session_id:
        raise ApiError(401, "请先登录")
    user = load_session(session_id)
    if not user:
        raise ApiError(401, "会话已失效，请重新登录")
    return [session_id, user]


def require_role(user: dict[str, Any], allowed: Iterable[str]) -> None:
    """校验链第 2 步：角色校验。不匹配抛 403。"""
    role = user.get("role") if isinstance(user, dict) else None
    if role not in tuple(allowed):
        raise ApiError(403, "当前角色无权执行该操作")


def require_owner(user: dict[str, Any], owner_id: Any) -> None:
    """校验链第 3 步：资源 owner 校验。非 owner 抛 403。"""
    user_id = user.get("user_id") if isinstance(user, dict) else None
    try:
        if int(user_id) == int(owner_id):
            return
    except (TypeError, ValueError):
        pass
    raise ApiError(403, "无权访问该资源")


def require_business_rule(condition: bool, status: int, message: str) -> None:
    """校验链第 4 步：业务规则校验，失败即抛对应 ApiError。"""
    if not condition:
        raise ApiError(status, message)

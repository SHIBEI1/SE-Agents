"""字段校验、ISO-8601 starts_at 解析、统一 422 fields 错误构造。

本模块只依赖 Python 标准库，供 auth_service、activity_service、registration_service
与各路由模块复用，避免在多个文件里重复定义校验规则或错误格式。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

# 角色与状态取值（与共享契约、schema.sql 的 CHECK 约束保持一致）
ROLES: tuple[str, ...] = ("student", "club_leader", "admin")
ACTIVITY_STATUSES: tuple[str, ...] = ("draft", "published")
REGISTRATION_STATUSES: tuple[str, ...] = ("registered",)

# 字段长度上限，避免异常超长输入
USERNAME_MAX_LEN = 64
PASSWORD_MIN_LEN = 6
PASSWORD_MAX_LEN = 128
DISPLAY_NAME_MAX_LEN = 64
TITLE_MAX_LEN = 200
LOCATION_MAX_LEN = 200
DESCRIPTION_MAX_LEN = 2000

# starts_at 允许的输入格式（ISO-8601 日期时间，不含纯日期）
STARTS_AT_FORMATS: tuple[str, ...] = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
)


def _is_missing(value: Any) -> bool:
    """判断字段是否缺失：None 或只含空白字符的字符串。"""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    return False


def _as_text(value: Any) -> str:
    """把任意输入归一为去空白字符串；非字符串按空串处理，交由必填校验报错。"""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


def parse_starts_at(value: Any) -> tuple[str | None, str | None]:
    """解析活动开始时间。

    返回 (normalized, error)：
    - 成功时 normalized 为 'YYYY-MM-DDTHH:MM:SS' 文本，error 为 None；
    - 失败时 normalized 为 None，error 为中文错误说明。

    纯日期（如 '2026-05-01'）或空串均视为非法，与共享契约要求一致。
    """
    if _is_missing(value):
        return None, "活动时间不能为空，格式为 YYYY-MM-DDTHH:MM"
    text = _as_text(value)
    if not text:
        return None, "活动时间格式不正确，应为 YYYY-MM-DDTHH:MM"
    # 明确拒绝纯日期（长度 10 且不含时间分隔）
    if len(text) == 10 and text.count("-") == 2:
        return None, "活动时间需包含具体时刻，格式为 YYYY-MM-DDTHH:MM"
    for fmt in STARTS_AT_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.strftime("%Y-%m-%dT%H:%M:%S"), None
    # 兜底尝试 datetime.fromisoformat（处理带毫秒或时区的输入）
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None, "活动时间格式不正确，应为 YYYY-MM-DDTHH:MM"
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S"), None


def normalize_starts_at(value: Any) -> str | None:
    """仅返回归一化后的时间文本，便于调用方简化分支。"""
    normalized, _ = parse_starts_at(value)
    return normalized


def is_valid_starts_at(value: Any) -> bool:
    """判断 starts_at 是否可解析。"""
    normalized, _ = parse_starts_at(value)
    return normalized is not None


def _check_text_field(
    fields: dict[str, str],
    payload: dict[str, Any],
    name: str,
    label: str,
    max_len: int | None = None,
) -> str:
    """校验普通文本字段，返回去空白后的值（即使出错也返回空串以继续收集其余错误）。"""
    raw = payload.get(name)
    if _is_missing(raw):
        fields[name] = f"{label}不能为空"
        return ""
    text = _as_text(raw)
    if not text:
        fields[name] = f"{label}格式不正确"
        return ""
    if max_len is not None and len(text) > max_len:
        fields[name] = f"{label}不能超过 {max_len} 个字符"
        return ""
    return text


def validate_register_payload(payload: Any) -> tuple[dict[str, str], dict[str, str]]:
    """校验注册请求体。

    返回 (cleaned, fields)：
    - fields 为空表示通过，cleaned 含 username/password/role/display_name；
    - fields 非空时逐字段给出中文错误，供 422 VALIDATION_ERROR 使用。
    """
    fields: dict[str, str] = {}
    cleaned: dict[str, str] = {}
    if not isinstance(payload, dict):
        fields["_body"] = "请求体必须为 JSON 对象"
        return cleaned, fields

    username = _check_text_field(fields, payload, "username", "用户名", USERNAME_MAX_LEN)
    if username:
        cleaned["username"] = username

    raw_password = payload.get("password")
    if _is_missing(raw_password):
        fields["password"] = "密码不能为空"
    elif not isinstance(raw_password, str):
        fields["password"] = "密码格式不正确"
    else:
        password = raw_password.strip()
        if len(password) < PASSWORD_MIN_LEN:
            fields["password"] = f"密码至少 {PASSWORD_MIN_LEN} 位"
        elif len(password) > PASSWORD_MAX_LEN:
            fields["password"] = f"密码不能超过 {PASSWORD_MAX_LEN} 位"
        else:
            cleaned["password"] = password

    role = _as_text(payload.get("role"))
    if not role:
        fields["role"] = "角色不能为空"
    elif role not in ROLES:
        fields["role"] = "角色只能是 student、club_leader 或 admin"
    else:
        cleaned["role"] = role

    display_name = _check_text_field(
        fields, payload, "display_name", "显示姓名", DISPLAY_NAME_MAX_LEN
    )
    if display_name:
        cleaned["display_name"] = display_name

    return cleaned, fields


def validate_login_payload(payload: Any) -> tuple[dict[str, str], dict[str, str]]:
    """校验登录请求体，返回 (cleaned, fields)。"""
    fields: dict[str, str] = {}
    cleaned: dict[str, str] = {}
    if not isinstance(payload, dict):
        fields["_body"] = "请求体必须为 JSON 对象"
        return cleaned, fields

    username = _check_text_field(fields, payload, "username", "用户名", USERNAME_MAX_LEN)
    if username:
        cleaned["username"] = username

    raw_password = payload.get("password")
    if _is_missing(raw_password):
        fields["password"] = "密码不能为空"
    elif not isinstance(raw_password, str):
        fields["password"] = "密码格式不正确"
    else:
        cleaned["password"] = raw_password.strip()

    return cleaned, fields


def validate_activity_payload(payload: Any) -> tuple[dict[str, str], dict[str, str]]:
    """校验活动创建/编辑请求体。

    返回 (cleaned, fields)。cleaned 中的 starts_at 已归一为 ISO-8601 文本。
    """
    fields: dict[str, str] = {}
    cleaned: dict[str, str] = {}
    if not isinstance(payload, dict):
        fields["_body"] = "请求体必须为 JSON 对象"
        return cleaned, fields

    title = _check_text_field(fields, payload, "title", "活动名称", TITLE_MAX_LEN)
    if title:
        cleaned["title"] = title

    normalized, error = parse_starts_at(payload.get("starts_at"))
    if error is not None:
        fields["starts_at"] = error
    else:
        cleaned["starts_at"] = normalized or ""

    location = _check_text_field(fields, payload, "location", "活动地点", LOCATION_MAX_LEN)
    if location:
        cleaned["location"] = location

    description = _check_text_field(
        fields, payload, "description", "活动说明", DESCRIPTION_MAX_LEN
    )
    if description:
        cleaned["description"] = description

    return cleaned, fields


def parse_activity_id(value: Any) -> int | None:
    """解析路径中的活动 id；仅接受纯数字正整数，非法返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text.isdigit():
        return None
    try:
        parsed = int(text)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def build_validation_error(fields: dict[str, str]) -> dict[str, Any]:
    """构造 422 VALIDATION_ERROR 的 error 负载（不含外层 ok 包装）。

    与其他模块错误负载结构一致：{code, message, fields}。
    """
    return {
        "code": "422 VALIDATION_ERROR",
        "message": "提交内容校验未通过，请检查字段提示",
        "fields": dict(fields),
    }


def first_error_message(fields: dict[str, str]) -> str:
    """返回第一条字段错误文案，用于日志摘要或兜底提示。"""
    for value in fields.values():
        if value:
            return value
    return "提交内容校验未通过"


def merge_errors(*groups: dict[str, str]) -> dict[str, str]:
    """合并多个字段错误字典，后者覆盖前者同名键。"""
    merged: dict[str, str] = {}
    for group in groups:
        if group:
            merged.update(group)
    return merged


def has_errors(fields: dict[str, str] | None) -> bool:
    """判断错误字典是否包含任意错误。"""
    return bool(fields)


def filter_allowed_keys(payload: dict[str, Any], allowed: Iterable[str]) -> dict[str, Any]:
    """仅保留允许的字段，避免未知字段进入服务层。"""
    allowed_set = set(allowed)
    return {key: value for key, value in payload.items() if key in allowed_set}

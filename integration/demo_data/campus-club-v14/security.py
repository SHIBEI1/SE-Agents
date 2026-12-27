"""密码哈希、会话标识与 Cookie 处理工具。

本模块只负责安全原语，不访问数据库：
- hash_password / verify_password：随机盐 PBKDF2-HMAC-SHA256，禁止明文存储。
- generate_session_id：不可预测随机会话标识。
- build_session_cookie / clear_session_cookie：构造 Set-Cookie 头。
- get_session_id_from_headers：从请求头提取裸 session_id 值。

会话有效期小时数统一从 db.resolve_session_ttl_hours 读取，
避免在多个模块各写一份不同取值。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Iterable, Optional

# 口令哈希参数：唯一来源，其它模块需要时从此处导入，不得另写一份不同取值。
PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 240_000
PBKDF2_SALT_BYTES = 16
PBKDF2_DKLEN = 32

# 会话标识随机字节数（token_hex 后长度为其两倍）。
SESSION_ID_BYTES = 32

# Cookie 名称与属性。
SESSION_COOKIE_NAME = "session_id"
SESSION_COOKIE_PATH = "/"

_HASH_PREFIX = "pbkdf2_sha256"
_SEPARATOR = "$"


def _encode_salt(salt: bytes) -> str:
    return salt.hex()


def _decode_salt(text: str) -> bytes:
    return bytes.fromhex(text)


def hash_password(password: str) -> str:
    """生成带随机盐的 PBKDF2 哈希字符串。

    格式为 ``pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>``，
    解析时以字符串内嵌参数为准，便于后续平滑提升迭代次数。
    """
    if not isinstance(password, str) or password == "":
        raise ValueError("password must be a non-empty string")
    salt = secrets.token_bytes(PBKDF2_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
        dklen=PBKDF2_DKLEN,
    )
    return _SEPARATOR.join(
        (_HASH_PREFIX, str(PBKDF2_ITERATIONS), _encode_salt(salt), digest.hex())
    )


def verify_password(password: str, stored_hash: str) -> bool:
    """常量时间比较校验密码；任何格式异常均返回 False 而不抛出。"""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    if password == "":
        return False
    parts = stored_hash.split(_SEPARATOR)
    if len(parts) != 4:
        return False
    prefix, iterations_text, salt_hex, hash_hex = parts
    if prefix != _HASH_PREFIX:
        return False
    try:
        iterations = int(iterations_text)
        salt = _decode_salt(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    if iterations <= 0 or not salt or not expected:
        return False
    try:
        candidate = hashlib.pbkdf2_hmac(
            PBKDF2_ALGORITHM,
            password.encode("utf-8"),
            salt,
            iterations,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def generate_session_id() -> str:
    """生成不可预测的随机会话标识。"""
    return secrets.token_hex(SESSION_ID_BYTES)


def build_session_cookie(session_id: str, max_age_seconds: int) -> str:
    """构造 Set-Cookie 响应头的值。

    属性：HttpOnly、SameSite=Lax、Path=/、Max-Age。
    本函数只接收裸 session_id 字符串；若调用方持有 dict 请先取出其中字段。
    """
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("session_id must be a non-empty string")
    if int(max_age_seconds) <= 0:
        raise ValueError("max_age_seconds must be positive")
    return (
        f"{SESSION_COOKIE_NAME}={session_id}; "
        f"Path={SESSION_COOKIE_PATH}; HttpOnly; SameSite=Lax; "
        f"Max-Age={int(max_age_seconds)}"
    )


def clear_session_cookie() -> str:
    """构造清除会话 Cookie 的 Set-Cookie 头的值。"""
    return (
        f"{SESSION_COOKIE_NAME}=; "
        f"Path={SESSION_COOKIE_PATH}; HttpOnly; SameSite=Lax; Max-Age=0"
    )


def _iter_header_values(headers: object) -> list[str]:
    """兼容 dict、[(name, value), ...] 以及 http.client.HTTPMessage。"""
    values: list[str] = []
    if headers is None:
        return values
    get_all = getattr(headers, "get_all", None)
    if callable(get_all):
        found = get_all("Cookie")
        if found:
            values.extend(found)
        elif found is not None:
            values.append(found)
        return [v for v in values if isinstance(v, str)]
    if isinstance(headers, dict):
        for name, value in headers.items():
            if isinstance(name, str) and name.lower() == "cookie" and isinstance(value, str):
                values.append(value)
        return values
    if isinstance(headers, Iterable):
        for item in headers:
            if (
                isinstance(item, (tuple, list))
                and len(item) == 2
                and isinstance(item[0], str)
                and isinstance(item[1], str)
                and item[0].lower() == "cookie"
            ):
                values.append(item[1])
    return values


def get_session_id_from_headers(headers: object) -> Optional[str]:
    """从请求头集合中提取裸 session_id 值；缺失或为空时返回 None。

    仅支持直接用该函数，禁止在其它模块另行解析 Cookie 字符串。
    """
    for raw in _iter_header_values(headers):
        for pair in raw.split(";"):
            piece = pair.strip()
            if not piece or "=" not in piece:
                continue
            name, _, value = piece.partition("=")
            if name.strip() == SESSION_COOKIE_NAME:
                token = value.strip().strip('"')
                if token:
                    return token
    return None

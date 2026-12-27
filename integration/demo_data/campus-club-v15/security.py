"""安全工具：PBKDF2-HMAC 随机盐密码哈希与校验、单一 Cookie 解析函数。

本模块只定义密码哈希参数与会话 Cookie 名称，其他模块需从本模块导入复用，
不要在别处重复定义不同取值。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

# ---- 共享常量（其他模块必须从此处导入）----
PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 120_000
PBKDF2_SALT_BYTES = 16
PBKDF2_DKLEN = 32

PASSWORD_HASH_PREFIX = "pbkdf2_sha256"

SESSION_COOKIE_NAME = "session_id"


def _b64(data: bytes) -> str:
    """URL 安全 base64 编码，去掉填充以便逗号分隔存储。"""
    import base64

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    import base64

    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def hash_password(password: str) -> str:
    """使用随机盐计算 PBKDF2-HMAC 哈希，返回可存储的哈希字符串。

    格式：pbkdf2_sha256$<iterations>$<salt_b64>$<hash_b64>
    明文密码绝不落库、不返回。
    """
    if not isinstance(password, str) or password == "":
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(PBKDF2_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
        dklen=PBKDF2_DKLEN,
    )
    return f"{PASSWORD_HASH_PREFIX}${PBKDF2_ITERATIONS}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:
    """校验明文密码与存储哈希是否匹配，任何格式异常均返回 False。"""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != PASSWORD_HASH_PREFIX:
        return False
    try:
        iterations = int(parts[1])
        salt = _unb64(parts[2])
        expected = _unb64(parts[3])
    except (ValueError, TypeError):
        return False
    if iterations <= 0 or len(expected) == 0:
        return False
    try:
        digest = hashlib.pbkdf2_hmac(
            PBKDF2_ALGORITHM,
            password.encode("utf-8"),
            salt,
            iterations,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def parse_cookie_header(cookie_header: str | None) -> dict[str, str]:
    """解析 Cookie 请求头为键值字典。空或 None 时返回空字典。"""
    cookies: dict[str, str] = {}
    if not cookie_header:
        return cookies
    for raw_part in cookie_header.split(";"):
        part = raw_part.strip()
        if not part:
            continue
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if not name:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        if name not in cookies:
            cookies[name] = value
    return cookies


def extract_session_id(cookie_header: str | None) -> str | None:
    """项目内唯一的 Cookie 解析函数：从请求头提取裸 session_id。

    只保留首个出现的 session_id，去掉空白；为空或缺失返回 None。
    """
    cookies = parse_cookie_header(cookie_header)
    token = cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    token = token.strip()
    return token or None

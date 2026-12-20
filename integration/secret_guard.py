"""Keep configured credentials out of prompts, diagnostics and downloads."""
import json
import os
from functools import wraps

MASK = "[REDACTED_SECRET]"


def configured_secrets():
    values = {v.strip() for k, v in os.environ.items()
              if k.upper().endswith("API_KEY") and len(v.strip()) >= 8}
    return sorted(values, key=len, reverse=True)


def redact_secrets(text):
    if not text:
        return text
    for key in configured_secrets():
        for form in {key, json.dumps(key)[1:-1], json.dumps(key, ensure_ascii=False)[1:-1]}:
            text = text.replace(form, MASK)
    return text


def guard_request(*parts):
    if any(part != redact_secrets(part) for part in parts):
        raise ValueError("安全拦截：请求包含已配置的 API 密钥，已阻止发送。")


def protected_export(render):
    @wraps(render)
    def safe(*args, **kwargs):
        return redact_secrets(render(*args, **kwargs))
    return safe

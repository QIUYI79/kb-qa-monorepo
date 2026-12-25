"""Secret redaction for logs, traces and error messages (kb-qa side)."""
from __future__ import annotations

import os
import re
from typing import Any

_SECRET_ENV_TOKENS = ("KEY", "SECRET", "TOKEN", "PASSWORD")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}\b", re.IGNORECASE)
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{6,}", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"(?i)(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[^\s,'\";]+['\"]?"
)


def redact_secrets(text: Any) -> str:
    """Mask API keys, bearer tokens and env secret values before logging."""
    value = str(text if text is not None else "")
    for name, raw in os.environ.items():
        if not any(tok in name.upper() for tok in _SECRET_ENV_TOKENS):
            continue
        secret = (raw or "").strip()
        if len(secret) >= 6 and secret in value:
            value = value.replace(secret, "[REDACTED_SECRET]")
    value = _SK_RE.sub("[REDACTED_KEY]", value)
    value = _BEARER_RE.sub("[REDACTED_AUTH]", value)
    value = _KV_SECRET_RE.sub("[REDACTED_SECRET]", value)
    return value


def redact_obj(value: Any) -> Any:
    """Recursively redact strings in a JSON-like object without mutating it."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {
            (redact_secrets(k) if isinstance(k, str) else k): redact_obj(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_obj(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_obj(item) for item in value)
    return value
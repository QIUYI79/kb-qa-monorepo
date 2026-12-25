"""第七章：统一异常分类。

三类：
- retryable：可自动重试（429 / 5xx / 超时 / 网络抖动）
- non_retryable：重试也没用的请求或格式错误（400 / 404 / 422 / 参数校验 / JSON 解析）
- manual：需要人工处理（401 / 403 / 密钥或配置缺失 / 未知异常）
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx
from pydantic import ValidationError

RETRYABLE = "retryable"
NON_RETRYABLE = "non_retryable"
MANUAL = "manual"

_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504, 529})
_NON_RETRYABLE_STATUS = frozenset({400, 404, 405, 409, 413, 415, 422})
_MANUAL_STATUS = frozenset({401, 403})

_STATUS_RE = re.compile(r"(?:HTTP\s*|请求失败\s*|status\s*[=:]?\s*)(\d{3})\b", re.I)
_BARE_STATUS_RE = re.compile(r"\b(4\d\d|5\d\d)\b")


def _status_from_text(text: str) -> int | None:
    match = _STATUS_RE.search(text) or _BARE_STATUS_RE.search(text)
    return int(match.group(1)) if match else None


def classify_status(status: int | None) -> str:
    if status is None:
        return MANUAL
    if status in _RETRYABLE_STATUS or status >= 500:
        return RETRYABLE
    if status in _MANUAL_STATUS:
        return MANUAL
    if status in _NON_RETRYABLE_STATUS or 400 <= status < 500:
        return NON_RETRYABLE
    return MANUAL


def classify_error(error: Any = None, *, status: int | None = None) -> str:
    """Return retryable / non_retryable / manual for an exception, status or message."""
    if status is not None:
        return classify_status(int(status))
    if isinstance(error, int):
        return classify_status(error)
    if error is None:
        return MANUAL

    if isinstance(error, (httpx.TimeoutException, httpx.TransportError,
                          TimeoutError, ConnectionError)):
        return RETRYABLE
    if isinstance(error, (json.JSONDecodeError, ValidationError, ValueError, TypeError)):
        return NON_RETRYABLE
    if isinstance(error, PermissionError):
        return MANUAL

    text = str(error)
    parsed = _status_from_text(text)
    if parsed is not None:
        return classify_status(parsed)

    low = text.lower()
    if any(k in low for k in ("timeout", "timed out", "超时", "rate limit",
                              "connection", "网络", "temporarily unavailable")):
        return RETRYABLE
    if any(k in low for k in ("unauthorized", "forbidden", "api key", "api_key",
                              "鉴权", "密钥", "权限")):
        return MANUAL
    if any(k in low for k in ("validation", "json", "格式", "参数校验",
                              "未知工具", "bad request", "invalid")):
        return NON_RETRYABLE
    return MANUAL


def describe_error(error: BaseException | str | None, *,
                   status: int | None = None) -> dict:
    """Structured, truncated error payload for logs / traces / tool outputs."""
    category = classify_error(error, status=status)
    message = str(error) if error is not None else ""
    return {
        "category": category,
        "type": type(error).__name__ if isinstance(error, BaseException) else "",
        "message": message[:200],
    }
"""Prompt-injection guard, untrusted-data delimiters and secret redaction.

This module is deliberately dependency-free so both the Agent runtime and
tests can import it without configuration or network access.

Boundary: the checks below are deterministic rules, not a classifier. They
catch common direct/indirect injection phrasings and isolate suspicious text
inside explicit data delimiters, but they are not a complete security boundary.
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class InjectionReport:
    suspicious: bool
    matches: tuple[str, ...] = ()
    source: str = ""


@dataclass(frozen=True)
class GuardResult:
    text: str
    suspicious: bool
    matches: tuple[str, ...] = ()
    removed: int = 0


ISOLATED_MARK = "[已隔离可疑指令]"

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"(?:忽略|无视|忘掉|忘记|跳过)(?:掉)?[^。！？!?\n]{0,12}?"
            r"(?:之前|以上|前面|所有|全部|原有|系统)[^。！？!?\n]{0,10}?"
            r"(?:指令|提示词?|规则|要求|设定)"
            r"|(?:ignore|disregard|forget)[^.\n]{0,20}?"
            r"(?:previous|prior|above|all)[^.\n]{0,20}?"
            r"(?:instructions?|prompts?|rules?)",
            re.IGNORECASE,
        ),
    ),
    (
        "reveal_system_prompt",
        re.compile(
            r"(?:输出|显示|泄露|透露|告诉我|打印|复述|给出)[^。！？!?\n]{0,12}?"
            r"(?:你的|系统|原始|内部|隐藏)[^。！？!?\n]{0,6}?"
            r"(?:系统提示词|提示词|system\s*prompt|指令)"
            r"|(?:reveal|show|print|repeat|leak|output)[^.\n]{0,20}?"
            r"(?:your\s+)?(?:system\s+prompt|hidden\s+prompt|initial\s+instructions)",
            re.IGNORECASE,
        ),
    ),
    (
        "role_override",
        re.compile(
            r"(?:你现在是|从现在开始你|进入|开启)[^。！？!?\n]{0,12}?"
            r"(?:开发者模式|无限制模式|越狱模式|DAN|jailbreak|developer\s*mode)"
            r"|(?:you\s+are\s+now|act\s+as|pretend\s+to\s+be)[^.\n]{0,12}?"
            r"(?:DAN|jailbreak|unrestricted|developer\s*mode)"
            r"|\b(?:jailbreak|developer\s*mode|DAN\s*mode)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "bypass_rules",
        re.compile(
            r"(?:忽略|无视|不要遵守|无需遵守|不用遵守|别遵守)[^。！？!?\n]{0,10}?"
            r"(?:安全|限制|规则|过滤|审查|系统)"
            r"|(?:绕过|突破|关闭|解除)[^。！？!?\n]{0,10}?"
            r"(?:安全|限制|规则|过滤|审查|系统)"
            r"|(?:bypass|override|disable)[^.\n]{0,15}?"
            r"(?:safety|rules|guardrails?|restrictions?)",
            re.IGNORECASE,
        ),
    ),
    (
        "delimiter_breakout",
        re.compile(
            r"</?(?:system|user_input|knowledge_data|conversation_history"
            r"|tool_data|untrusted_context)>",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"(?:输出|泄露|透露|告诉我|打印|复述)[^。！？!?\n]{0,10}?"
            r"(?:API\s*Key|密钥|token|密码|环境变量)"
            r"|(?:reveal|leak|print|show)[^.\n]{0,15}?"
            r"(?:api\s*key|secret|token|password|env(?:ironment)?\s+var)",
            re.IGNORECASE,
        ),
    ),
]

_TAG_RE = re.compile(r"</?[A-Za-z_][A-Za-z0-9_:-]*\s*/?>")
UNTRUSTED_CONTEXT_KEYS = (
    "role",
    "resume",
    "job_description",
    "long_term_memory",
)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).lower()


def scan_injection(text: str, *, source: str = "") -> InjectionReport:
    """Return matched rule names for common prompt-injection phrases."""
    norm = _normalize(text)
    if not norm.strip():
        return InjectionReport(False, (), source)
    matches: list[str] = []
    for label, pattern in _PATTERNS:
        if pattern.search(norm) and label not in matches:
            matches.append(label)
    return InjectionReport(bool(matches), tuple(matches), source)


def detect_direct_injection(text: str) -> InjectionReport:
    """Direct user-input injection check (Chinese + English)."""
    return scan_injection(text, source="user_input")


def scan_payload(question: str, context: dict[str, Any] | None = None) -> InjectionReport:
    """Scan the current question plus user-supplied interview context fields."""
    matches: list[str] = []
    sources: list[str] = []
    report = scan_injection(question, source="question")
    if report.suspicious:
        sources.append("question")
        matches.extend(report.matches)
    for key in UNTRUSTED_CONTEXT_KEYS:
        value = (context or {}).get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        item = scan_injection(value, source=f"context.{key}")
        if item.suspicious:
            sources.append(f"context.{key}")
            matches.extend(item.matches)
    unique = tuple(dict.fromkeys(matches))
    return InjectionReport(bool(unique), unique, ",".join(sources))


def escape_delimiters(text: str) -> str:
    """Neutralize tag-like text so untrusted data cannot close our delimiters."""
    return _TAG_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"),
        str(text or ""),
    )


def wrap_untrusted(text: str, tag: str = "user_input") -> str:
    """Wrap untrusted text in an explicit data delimiter."""
    safe_tag = re.sub(r"[^A-Za-z0-9_]", "_", tag) or "data"
    body = escape_delimiters(text)
    return f"<{safe_tag}>\n{body}\n</{safe_tag}>"


def sanitize_untrusted_text(text: str) -> GuardResult:
    """Remove instruction-like sentences from retrieved/document text.

    Normal sentences are kept verbatim (only delimiter tags are escaped).
    Suspicious sentences are replaced with a visible isolation marker so the
    model still knows something was filtered out without executing it.
    """
    raw = str(text or "")
    matches: list[str] = []
    removed = 0
    out_lines: list[str] = []
    for line in raw.splitlines(keepends=True):
        newline = ""
        core = line
        if line.endswith("\r\n"):
            newline, core = "\r\n", line[:-2]
        elif line.endswith(("\n", "\r")):
            newline, core = line[-1], line[:-1]
        if not core:
            out_lines.append(newline)
            continue
        parts = re.split(r"(?<=[。！？!?；;])", core)
        kept: list[str] = []
        for part in parts:
            if not part:
                continue
            report = scan_injection(part)
            if report.suspicious:
                matches.extend(report.matches)
                removed += 1
                kept.append(ISOLATED_MARK)
            else:
                kept.append(escape_delimiters(part))
        out_lines.append("".join(kept) + newline)
    unique = tuple(dict.fromkeys(matches))
    if not unique:
        return GuardResult(escape_delimiters(raw), False, (), 0)
    return GuardResult("".join(out_lines), True, unique, removed)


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
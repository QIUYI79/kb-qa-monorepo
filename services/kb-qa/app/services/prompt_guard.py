"""Rule-based prompt-injection guard for kb-qa prompts.

kb-qa keeps its own copy instead of importing agent_runtime so the RAG service
can still run as a standalone container. The rules mirror
``agent_runtime.security`` for common direct/indirect injection phrasing.
Boundary: deterministic rules + delimiters + sentence isolation, not a complete
security boundary.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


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


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).lower()


def scan_injection(text: str, *, source: str = "") -> InjectionReport:
    norm = _normalize(text)
    if not norm.strip():
        return InjectionReport(False, (), source)
    matches: list[str] = []
    for label, pattern in _PATTERNS:
        if pattern.search(norm) and label not in matches:
            matches.append(label)
    return InjectionReport(bool(matches), tuple(matches), source)


def escape_delimiters(text: str) -> str:
    return _TAG_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"),
        str(text or ""),
    )


def wrap_user_input(text: str) -> str:
    return f"<user_input>\n{escape_delimiters(text)}\n</user_input>"


def sanitize_data_text(text: str) -> GuardResult:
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
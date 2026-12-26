"""Environment access and startup validation for the standalone Agent runtime.

Rules:
- never echo environment values in error messages (they may be secrets);
- report variable names + actionable fix only;
- startup validation is exposed as a report so HTTP lifespan and the
  preflight CLI share the same checks.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv


def _load_env() -> None:
    # Editable install from the monorepo: prefer the repository-root .env.
    root_env = Path(__file__).resolve().parents[4] / ".env"
    if root_env.exists():
        load_dotenv(dotenv_path=root_env)
    else:
        load_dotenv()


_load_env()


KEY_ENV_CANDIDATES = (
    "AGENT_LLM_API_KEY",
    "LLM_API_KEY",
    "SILICONFLOW_API_KEY",
    "EMBEDDING_API_KEY",
)
DEFAULT_AGENT_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_AGENT_MODEL = "deepseek-ai/DeepSeek-V3"
MCP_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
MCP_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
MCP_VALUES = MCP_TRUE_VALUES | MCP_FALSE_VALUES


@dataclass(frozen=True)
class ConfigIssue:
    name: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"name": self.name, "message": self.message}


@dataclass
class ConfigReport:
    service: str
    errors: list[ConfigIssue] = field(default_factory=list)
    warnings: list[ConfigIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "service": self.service,
            "ok": self.ok,
            "errors": [item.as_dict() for item in self.errors],
            "warnings": [item.as_dict() for item in self.warnings],
        }

    def format(self) -> str:
        status = "通过" if self.ok else "失败"
        lines = [f"[{self.service}] 配置校验{status}"]
        for item in self.errors:
            lines.append(f"ERROR {item.name}: {item.message}")
        for item in self.warnings:
            lines.append(f"WARN  {item.name}: {item.message}")
        return "\n".join(lines)


class ConfigError(RuntimeError):
    """Raised on startup when required configuration is missing or invalid."""

    def __init__(self, report: ConfigReport) -> None:
        self.report = report
        super().__init__(report.format())


def get_env(name: str, default: str | None = None) -> str | None:
    return os.getenv(name, default)


def has_real_api_key() -> bool:
    for name in KEY_ENV_CANDIDATES:
        value = (get_env(name) or "").strip()
        if value and not value.startswith("sk-xxx"):
            return True
    return False


def get_api_key() -> str:
    for name in KEY_ENV_CANDIDATES:
        value = (get_env(name) or "").strip()
        if value and not value.startswith("sk-xxx"):
            return value
    raise RuntimeError(
        "未找到可用 LLM API Key：在仓库根 .env 设置 AGENT_LLM_API_KEY"
        "（或 LLM_API_KEY / SILICONFLOW_API_KEY / EMBEDDING_API_KEY）"
        "为真实值，不能为空或以 sk-xxx 开头"
    )


def validate_agent_config() -> ConfigReport:
    """Validate env consumed by interview_agent / agent_runtime.

    Defaults mirror runtime code. Messages never include raw env values.
    """
    report = ConfigReport(service="interview_agent")

    def add_error(name: str, message: str) -> None:
        report.errors.append(ConfigIssue(name, message))

    def add_warning(name: str, message: str) -> None:
        report.warnings.append(ConfigIssue(name, message))

    if not has_real_api_key():
        add_error(
            "API_KEY",
            "缺少可用 LLM API Key：在仓库根 .env 设置 AGENT_LLM_API_KEY"
            "（或 LLM_API_KEY / SILICONFLOW_API_KEY / EMBEDDING_API_KEY）"
            "为真实值，不能为空或以 sk-xxx 开头",
        )

    def required_text(name: str, default: str) -> str | None:
        raw = get_env(name)
        if raw is None:
            return default
        value = raw.strip()
        if not value:
            add_error(name, "不能为空；留空会覆盖默认值，请填写真实配置或删除该行")
            return None
        return value

    def check_url(name: str, value: str | None) -> None:
        if value is None:
            return
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            add_error(name, "必须是 http:// 或 https:// 开头的完整 URL")

    def check_number(
        name: str,
        *,
        integer: bool = False,
        minimum: float | None = None,
        strictly_positive: bool = False,
    ) -> float | int | None:
        raw = get_env(name)
        if raw is None or not raw.strip():
            return None
        text = raw.strip()
        try:
            value: float | int = int(text) if integer else float(text)
        except ValueError:
            add_error(name, "必须是整数" if integer else "必须是数字")
            return None
        if not integer and not math.isfinite(float(value)):
            add_error(name, "必须是有限数字")
            return None
        if strictly_positive and value <= 0:
            add_error(name, "必须大于 0")
        elif minimum is not None and value < minimum:
            add_error(name, f"不能小于 {minimum}")
        return value

    def check_enum(name: str, allowed: frozenset[str] | set[str]) -> None:
        raw = get_env(name)
        if raw is None or not raw.strip():
            return
        value = raw.strip().lower()
        if value not in allowed:
            add_error(name, "可选值：" + " / ".join(sorted(allowed)))

    base_url = required_text("AGENT_LLM_BASE_URL", DEFAULT_AGENT_BASE_URL)
    check_url("AGENT_LLM_BASE_URL", base_url)
    required_text("AGENT_LLM_MODEL", DEFAULT_AGENT_MODEL)

    kb_qa_url = (get_env("KB_QA_BASE_URL") or "http://127.0.0.1:8000").strip()
    check_url("KB_QA_BASE_URL", kb_qa_url)

    for name in (
        "LLM_TIMEOUT_CONNECT",
        "LLM_TIMEOUT_READ",
        "LLM_TIMEOUT_WRITE",
        "LLM_TIMEOUT_POOL",
        "TOOL_TIMEOUT",
    ):
        check_number(name, strictly_positive=True)

    for name in ("LLM_RETRY_BACKOFF_BASE", "LLM_RETRY_MAX_DELAY"):
        check_number(name, minimum=0)
    for name in ("LLM_MAX_RETRIES", "LLM_DECIDE_MAX_RETRY", "SESSION_TOKEN_BUDGET"):
        check_number(name, integer=True, minimum=0)

    check_number("LLM_MAX_TOKENS", integer=True, strictly_positive=True)
    check_number("SESSION_TTL_SECONDS", integer=True, strictly_positive=True)
    check_number("SESSION_MAX_ITEMS", integer=True, strictly_positive=True)
    check_number("TRACE_MAX_CHARS", integer=True, minimum=1000)

    check_enum("MCP_ENABLED", MCP_VALUES)
    check_enum("PROMPT_VARIANT", {"baseline", "strict"})
    check_enum("LLM_JSON_MODE", {"0", "1"})
    check_enum("TRACE_ENABLED", {"0", "1"})

    redis_url = (get_env("SESSION_REDIS_URL") or "").strip()
    if redis_url:
        parsed = urlparse(redis_url)
        if parsed.scheme not in ("redis", "rediss") or not parsed.netloc:
            add_error("SESSION_REDIS_URL", "必须是 redis:// 或 rediss:// 开头的连接串")
    else:
        add_warning(
            "SESSION_REDIS_URL",
            "未配置：会话记忆使用进程内 LRU，服务重启会丢失",
        )

    budget = (get_env("SESSION_TOKEN_BUDGET") or "0").strip() or "0"
    if budget == "0":
        add_warning("SESSION_TOKEN_BUDGET", "为 0：未开启会话 token 预算")
    return report
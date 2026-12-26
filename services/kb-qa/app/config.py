"""配置读取与启动校验（配置项唯一入口）。

错误信息只报环境变量名和修复方式，不打印任何配置值，避免密钥泄漏。
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

# 用 __file__ 锚定项目根，不依赖 cwd —— 这条踩过坑
_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(dotenv_path=_ENV_FILE)


KEY_ENV_CANDIDATES = ("SILICONFLOW_API_KEY", "EMBEDDING_API_KEY", "LLM_API_KEY")
DEFAULT_EMBEDDING_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-large-zh-v1.5"
DEFAULT_LLM_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_LLM_MODEL = "deepseek-ai/DeepSeek-V3"
_DEV_JWT_SECRET = "dev-only-secret-please-change-0123456789abcdef"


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
    """embedding key 兜底链：新变量优先，旧变量兼容。"""
    for name in KEY_ENV_CANDIDATES:
        value = (get_env(name) or "").strip()
        if value and not value.startswith("sk-xxx"):
            return value
    raise RuntimeError(
        "未找到可用 embedding API Key：在 services/kb-qa/.env 设置 "
        "SILICONFLOW_API_KEY（或 EMBEDDING_API_KEY / LLM_API_KEY）"
        "为真实值，不能为空或以 sk-xxx 开头"
    )


def validate_kbqa_config() -> ConfigReport:
    """Validate env consumed by kb-qa API / Celery worker.

    Calls no network and never echoes env values.
    """
    report = ConfigReport(service="kb-qa")

    def add_error(name: str, message: str) -> None:
        report.errors.append(ConfigIssue(name, message))

    def add_warning(name: str, message: str) -> None:
        report.warnings.append(ConfigIssue(name, message))

    if not has_real_api_key():
        add_error(
            "API_KEY",
            "缺少可用 API Key：在 services/kb-qa/.env 设置 SILICONFLOW_API_KEY"
            "（或 EMBEDDING_API_KEY / LLM_API_KEY）为真实值，不能为空或以 sk-xxx 开头",
        )

    def required_text(name: str, default: str) -> str | None:
        raw = get_env(name)
        if raw is None:
            return default
        value = raw.strip()
        if not value:
            add_error(name, "不能为空；请填写真实配置或删除该行以使用默认值")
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
        maximum: float | None = None,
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
        elif maximum is not None and value > maximum:
            add_error(name, f"不能大于 {maximum}")
        return value

    def check_enum(name: str, allowed: frozenset[str] | set[str]) -> None:
        raw = get_env(name)
        if raw is None or not raw.strip():
            return
        if raw.strip().lower() not in allowed:
            add_error(name, "可选值：" + " / ".join(sorted(allowed)))

    embedding_url = required_text("EMBEDDING_BASE_URL", DEFAULT_EMBEDDING_BASE_URL)
    check_url("EMBEDDING_BASE_URL", embedding_url)
    required_text("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
    llm_url = required_text("LLM_BASE_URL", DEFAULT_LLM_BASE_URL)
    check_url("LLM_BASE_URL", llm_url)
    required_text("LLM_MODEL", DEFAULT_LLM_MODEL)

    chunk_size = check_number("CHUNK_SIZE", integer=True, strictly_positive=True)
    chunk_overlap = check_number("CHUNK_OVERLAP", integer=True, minimum=0)
    effective_size = chunk_size if chunk_size is not None else 200
    effective_overlap = chunk_overlap if chunk_overlap is not None else 50
    if (chunk_size is not None or chunk_overlap is not None) and effective_overlap >= effective_size:
        add_error("CHUNK_OVERLAP", "必须小于 CHUNK_SIZE，否则切分可能无法推进")

    check_number("JWT_EXPIRE_MINUTES", integer=True, strictly_positive=True)
    check_number("LLM_MAX_TOKENS", integer=True, strictly_positive=True)
    check_number("LLM_TEMPERATURE", minimum=0, maximum=2)
    check_number("RETRIEVAL_CACHE_TTL", minimum=0)
    check_number("RETRIEVAL_CACHE_MAXSIZE", integer=True, strictly_positive=True)
    check_number("TRACE_MAX_CHARS", integer=True, minimum=1000)

    check_enum("PROMPT_VARIANT", {"baseline", "strict"})
    check_enum("MCP_ENABLED", {"0", "1"})
    check_enum("LLM_JSON_MODE", {"0", "1"})
    check_enum("TRACE_ENABLED", {"0", "1"})
    check_enum("RETRIEVAL_CACHE_ENABLED", {"0", "1"})

    redis_url = (get_env("REDIS_URL") or "").strip()
    if redis_url:
        parsed = urlparse(redis_url)
        if parsed.scheme not in ("redis", "rediss") or not parsed.netloc:
            add_error("REDIS_URL", "必须是 redis:// 或 rediss:// 开头的连接串")

    jwt_secret = (get_env("JWT_SECRET") or "").strip()
    jwt_is_safe = bool(
        jwt_secret
        and jwt_secret != _DEV_JWT_SECRET
        and not jwt_secret.startswith("change-me")
        and len(jwt_secret.encode("utf-8")) >= 32
    )
    if not jwt_is_safe:
        add_warning(
            "JWT_SECRET",
            "未配置安全密钥或长度不足 32 字节：当前使用开发默认值，生产必须改为随机长串",
        )
    return report
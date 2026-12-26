"""Tests for agent_runtime config validation (no network, no key echo)."""
from __future__ import annotations

import json

from agent_runtime.config import (
    KEY_ENV_CANDIDATES,
    ConfigError,
    ConfigIssue,
    ConfigReport,
    validate_agent_config,
)


def _clear_keys(monkeypatch) -> None:
    for name in KEY_ENV_CANDIDATES:
        monkeypatch.delenv(name, raising=False)


def test_missing_key_error_is_clear_and_never_echoes_value(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("AGENT_LLM_BASE_URL", "not-a-url-sk-super-secret-123456")
    report = validate_agent_config()
    assert not report.ok
    assert any(issue.name == "API_KEY" for issue in report.errors)
    api_msg = next(i.message for i in report.errors if i.name == "API_KEY")
    assert "AGENT_LLM_API_KEY" in api_msg and "LLM_API_KEY" in api_msg
    text = report.format()
    assert "sk-super-secret-123456" not in text
    assert "not-a-url" not in text
    assert "AGENT_LLM_BASE_URL" in text  # variable name is fine


def test_valid_report_does_not_echo_key(monkeypatch):
    _clear_keys(monkeypatch)
    secret = "sk-unit-test-secret-abcdef"
    monkeypatch.setenv("AGENT_LLM_API_KEY", secret)
    monkeypatch.setenv("SESSION_REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setenv("SESSION_TOKEN_BUDGET", "200000")
    report = validate_agent_config()
    assert report.ok
    assert report.warnings == []
    dumped = json.dumps(report.as_dict(), ensure_ascii=False) + report.format()
    assert secret not in dumped


def test_invalid_values_reported_without_raw_values(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("AGENT_LLM_API_KEY", "sk-unit-test-secret-abcdef")
    monkeypatch.setenv("LLM_TIMEOUT_READ", "0")
    monkeypatch.setenv("TOOL_TIMEOUT", "nan")
    monkeypatch.setenv("LLM_MAX_RETRIES", "-1")
    monkeypatch.setenv("LLM_MAX_TOKENS", "not-a-number-secret")
    monkeypatch.setenv("MCP_ENABLED", "maybe")
    monkeypatch.setenv("PROMPT_VARIANT", "weird")
    monkeypatch.setenv("SESSION_REDIS_URL", "http://localhost:6379/0")
    monkeypatch.setenv("KB_QA_BASE_URL", "ftp://bad")
    report = validate_agent_config()
    assert not report.ok
    names = {issue.name for issue in report.errors}
    assert {
        "LLM_TIMEOUT_READ", "TOOL_TIMEOUT", "LLM_MAX_RETRIES", "LLM_MAX_TOKENS",
        "MCP_ENABLED", "PROMPT_VARIANT", "SESSION_REDIS_URL", "KB_QA_BASE_URL",
    } <= names
    text = report.format()
    for raw in ("not-a-number-secret", "http://localhost:6379/0", "ftp://bad", "maybe", "weird"):
        assert raw not in text


def test_warnings_for_in_memory_session_and_zero_budget(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("AGENT_LLM_API_KEY", "sk-unit-test-secret-abcdef")
    monkeypatch.delenv("SESSION_REDIS_URL", raising=False)
    monkeypatch.setenv("SESSION_TOKEN_BUDGET", "0")
    report = validate_agent_config()
    assert report.ok
    assert {i.name for i in report.warnings} == {
        "SESSION_REDIS_URL", "SESSION_TOKEN_BUDGET",
    }


def test_report_dict_and_config_error_format():
    report = ConfigReport(
        service="demo",
        errors=[ConfigIssue("EXAMPLE_KEY", "缺少示例配置")],
        warnings=[ConfigIssue("EXAMPLE_WARN", "仅提醒")],
    )
    assert report.ok is False
    assert report.as_dict() == {
        "service": "demo",
        "ok": False,
        "errors": [{"name": "EXAMPLE_KEY", "message": "缺少示例配置"}],
        "warnings": [{"name": "EXAMPLE_WARN", "message": "仅提醒"}],
    }
    err = ConfigError(report)
    assert "demo" in str(err) and "EXAMPLE_KEY: 缺少示例配置" in str(err)
    assert err.report is report
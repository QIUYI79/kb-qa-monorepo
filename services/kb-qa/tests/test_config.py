"""Tests for kb-qa config validation and startup wiring."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.config import (
    KEY_ENV_CANDIDATES,
    ConfigError,
    validate_kbqa_config,
)


def _clear_keys(monkeypatch) -> None:
    for name in KEY_ENV_CANDIDATES:
        monkeypatch.delenv(name, raising=False)


def test_missing_key_message_is_clear_and_no_value_echo(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("EMBEDDING_BASE_URL", "bad-url-sk-secret-123456")
    report = validate_kbqa_config()
    assert not report.ok
    msg = next(i.message for i in report.errors if i.name == "API_KEY")
    assert "SILICONFLOW_API_KEY" in msg
    assert "services/kb-qa/.env" in msg
    text = report.format()
    assert "sk-secret-123456" not in text and "bad-url" not in text


def test_valid_config_and_jwt_secret_warning(monkeypatch):
    _clear_keys(monkeypatch)
    secret = "sk-unit-test-secret-abcdef"
    monkeypatch.setenv("SILICONFLOW_API_KEY", secret)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    report = validate_kbqa_config()
    assert report.ok
    assert any(i.name == "JWT_SECRET" for i in report.warnings)
    assert secret not in json.dumps(report.as_dict(), ensure_ascii=False)

    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    report2 = validate_kbqa_config()
    assert report2.ok
    assert not any(i.name == "JWT_SECRET" for i in report2.warnings)


def test_invalid_values_reported_without_raw_values(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("SILICONFLOW_API_KEY", "sk-unit-test-secret-abcdef")
    monkeypatch.setenv("CHUNK_SIZE", "100")
    monkeypatch.setenv("CHUNK_OVERLAP", "100")
    monkeypatch.setenv("LLM_TEMPERATURE", "3")
    monkeypatch.setenv("LLM_MAX_TOKENS", "0")
    monkeypatch.setenv("JWT_EXPIRE_MINUTES", "abc-secret")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "ftp://not-http")
    monkeypatch.setenv("REDIS_URL", "http://localhost:6379/0")
    monkeypatch.setenv("PROMPT_VARIANT", "unknown")
    monkeypatch.setenv("MCP_ENABLED", "2")
    report = validate_kbqa_config()
    assert not report.ok
    names = {i.name for i in report.errors}
    assert {
        "CHUNK_OVERLAP", "LLM_TEMPERATURE", "LLM_MAX_TOKENS", "JWT_EXPIRE_MINUTES",
        "EMBEDDING_BASE_URL", "REDIS_URL", "PROMPT_VARIANT", "MCP_ENABLED",
    } <= names
    text = report.format()
    for raw in ("abc-secret", "ftp://not-http", "http://localhost:6379/0", "unknown"):
        assert raw not in text


def test_chunk_size_below_default_overlap_is_rejected(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("SILICONFLOW_API_KEY", "sk-unit-test-secret-abcdef")
    monkeypatch.setenv("CHUNK_SIZE", "30")
    monkeypatch.delenv("CHUNK_OVERLAP", raising=False)
    report = validate_kbqa_config()
    assert not report.ok
    assert any(i.name == "CHUNK_OVERLAP" for i in report.errors)


def test_kbqa_startup_lifespan_fails_fast_without_key(monkeypatch):
    _clear_keys(monkeypatch)
    from app.main import create_app

    with pytest.raises(ConfigError) as excinfo:
        with TestClient(create_app()):
            pass
    message = str(excinfo.value)
    assert "SILICONFLOW_API_KEY" in message
    assert "API_KEY" in message
"""Startup config validation wiring for interview_agent FastAPI lifespan."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent_runtime.config import KEY_ENV_CANDIDATES, ConfigError
from interview_agent import server


def _clear_keys(monkeypatch) -> None:
    for name in KEY_ENV_CANDIDATES:
        monkeypatch.delenv(name, raising=False)


def test_startup_fails_fast_without_api_key(monkeypatch):
    _clear_keys(monkeypatch)
    with pytest.raises(ConfigError) as excinfo:
        with TestClient(server.create_app()):
            pass
    message = str(excinfo.value)
    assert "API_KEY" in message
    assert "AGENT_LLM_API_KEY" in message


def test_startup_passes_with_key(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("AGENT_LLM_API_KEY", "sk-unit-test-key")
    monkeypatch.setenv("SESSION_REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.setenv("SESSION_TOKEN_BUDGET", "10000")
    with TestClient(server.create_app()) as client:
        assert client.get("/health").json() == {"status": "ok"}
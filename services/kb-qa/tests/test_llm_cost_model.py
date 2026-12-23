"""第二章：generator.ChatClient 的 usage 记录 / max_tokens / finish_reason；
query_rewrite 的 REWRITE_MODEL 选择。全部用 MockTransport，不联网。"""
import json
import logging

import httpx
import pytest

from app.services import generator, query_rewrite


def _ok_body(content="答案[1]", usage=None, finish_reason="stop"):
    return {
        "choices": [
            {"message": {"content": content}, "finish_reason": finish_reason}
        ],
        "usage": usage or {
            "prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28,
        },
    }


def _make_client(monkeypatch, tmp_path, handler, **kwargs):
    monkeypatch.setenv("SILICONFLOW_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_CALL_LOG", str(tmp_path / "llm_calls.jsonl"))
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return generator.ChatClient(http_client=http, **kwargs)


def _read_logs(tmp_path):
    path = tmp_path / "llm_calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_generator_chat_client_logs_usage(monkeypatch, tmp_path):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=_ok_body())

    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    monkeypatch.delenv("LLM_TEMPERATURE", raising=False)
    client = _make_client(monkeypatch, tmp_path, handler, feature="generate")

    assert client.chat([{"role": "user", "content": "q"}]) == "答案[1]"
    assert captured["payload"]["temperature"] == pytest.approx(0.2)

    logs = _read_logs(tmp_path)
    assert len(logs) == 1
    assert logs[0]["feature"] == "generate"
    assert logs[0]["total_tokens"] == 28
    assert logs[0]["ok"] is True


def test_generator_chat_client_sends_max_tokens_from_env(monkeypatch, tmp_path):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=_ok_body())

    monkeypatch.setenv("LLM_MAX_TOKENS", "64")
    client = _make_client(monkeypatch, tmp_path, handler)
    client.chat([{"role": "user", "content": "q"}])
    assert captured["payload"]["max_tokens"] == 64


def test_generator_chat_client_omits_max_tokens_without_env(monkeypatch, tmp_path):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=_ok_body())

    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    client = _make_client(monkeypatch, tmp_path, handler)
    client.chat([{"role": "user", "content": "q"}])
    assert "max_tokens" not in captured["payload"]


def test_generator_logs_failed_call(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(401, text="bad key")

    client = _make_client(monkeypatch, tmp_path, handler, feature="generate")
    with pytest.raises(RuntimeError):
        client.chat([{"role": "user", "content": "q"}])

    logs = _read_logs(tmp_path)
    assert len(logs) == 1
    assert logs[0]["ok"] is False
    assert logs[0]["error"] == "HTTP 401"


def test_generator_warns_when_finish_reason_is_length(monkeypatch, tmp_path, caplog):
    def handler(request):
        return httpx.Response(200, json=_ok_body(finish_reason="length"))

    client = _make_client(monkeypatch, tmp_path, handler)
    with caplog.at_level(logging.WARNING, logger="app.services.generator"):
        client.chat([{"role": "user", "content": "q"}])
    assert any("finish_reason=length" in r.message for r in caplog.records)


class _FakeLLM:
    def __init__(self, model=None, timeout=None, feature=None):
        _FakeLLM.seen.update(model=model, timeout=timeout, feature=feature)
        self.seen = _FakeLLM.seen

    def chat(self, messages, **extra):
        return " 改写后的查询 "


@pytest.fixture()
def rewrite_env(monkeypatch):
    _FakeLLM.seen = {}
    monkeypatch.setattr(generator, "ChatClient", _FakeLLM)
    monkeypatch.setenv("QUERY_REWRITE", "1")
    monkeypatch.setenv("QUERY_REWRITE_ALL", "1")
    return monkeypatch


def test_rewrite_uses_rewrite_model(rewrite_env):
    rewrite_env.setenv("REWRITE_MODEL", "small/model")
    assert query_rewrite.rewrite("咋整") == "改写后的查询"
    assert _FakeLLM.seen["model"] == "small/model"
    assert _FakeLLM.seen["feature"] == "rewrite"
    assert _FakeLLM.seen["timeout"] == 15.0


def test_rewrite_model_falls_back_when_empty(rewrite_env):
    rewrite_env.delenv("REWRITE_MODEL", raising=False)
    query_rewrite.rewrite("咋整")
    assert _FakeLLM.seen["model"] is None
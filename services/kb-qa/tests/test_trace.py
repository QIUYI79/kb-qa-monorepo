"""Tests for kb-qa tracing middleware and llm_call_log trace identity."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.core import trace as trace_mod
from app.main import create_app
from app.services import generator
from app.services.llm_call_log import log_llm_call


def test_middleware_uses_incoming_trace_headers(tmp_path, monkeypatch):
    log_path = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(log_path))
    app = create_app()
    client = TestClient(app)
    resp = client.get(
        "/health",
        headers={"X-Trace-Id": "tr_incoming123", "X-Session-Id": "sess-1", "X-User-Id": "user-1"},
    )
    assert resp.status_code == 200
    assert resp.headers["X-Trace-Id"] == "tr_incoming123"
    lines = [json.loads(l) for l in log_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    http_spans = [s for s in lines if s["trace_id"] == "tr_incoming123" and s["name"] == "http.request"]
    assert len(http_spans) == 1
    span = http_spans[0]
    assert span["component"] == "kb-qa"
    assert span["kind"] == "http"
    assert span["session_id"] == "sess-1"
    assert span["user_id"] == "user-1"
    assert span["attrs"]["path"] == "/health"
    assert span["attrs"]["status_code"] == 200
    assert span["status"] == "ok"


def test_middleware_generates_trace_id_when_missing(tmp_path, monkeypatch):
    log_path = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(log_path))
    resp = TestClient(create_app()).get("/health")
    tid = resp.headers["X-Trace-Id"]
    assert tid.startswith("tr_")
    lines = [json.loads(l) for l in log_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert any(s["trace_id"] == tid for s in lines)


def test_nested_span_records_parent_in_kbqa(tmp_path, monkeypatch):
    log_path = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(log_path))
    with trace_mod.trace_context("tr_nested", session_id="s", user_id="u"):
        with trace_mod.trace_span("outer", kind="retrieval") as outer:
            with trace_mod.trace_span("inner", kind="llm", attrs={"prompt_tokens": 7,
                                                                 "completion_tokens": 3}) as inner:
                inner.output = {"ok": True}
    lines = [json.loads(l) for l in log_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_name = {s["name"]: s for s in lines}
    assert by_name["inner"]["parent_id"] == outer.span_id
    assert by_name["outer"]["parent_id"] is None
    assert by_name["inner"]["output"] == {"ok": True}


def test_llm_call_log_carries_trace_identity(tmp_path, monkeypatch):
    calls = tmp_path / "llm_calls.jsonl"
    monkeypatch.setenv("LLM_CALL_LOG", str(calls))
    with trace_mod.trace_context("tr_cost", session_id="sess-cost", user_id="user-cost"):
        log_llm_call("generate", "deepseek-ai/DeepSeek-V3",
                     {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                     12.3)
    rec = json.loads(calls.read_text(encoding="utf-8").strip())
    assert rec["trace_id"] == "tr_cost"
    assert rec["session_id"] == "sess-cost"
    assert rec["user_id"] == "user-cost"
    assert rec["total_tokens"] == 15


def test_generator_prompt_variant_switch(monkeypatch):
    monkeypatch.delenv("PROMPT_VARIANT", raising=False)
    baseline = generator._system_prompt()
    monkeypatch.setenv("PROMPT_VARIANT", "strict")
    strict = generator._system_prompt()
    assert baseline != strict
    assert "资料中未提及" in strict or "未提及" in strict
    assert "不要标注任何引用编号" in strict
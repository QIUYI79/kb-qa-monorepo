"""Tests for observability: contextvars, span recording, truncation, summary."""
from __future__ import annotations

import json

import pytest

from agent_runtime import observability as obs


def test_ids_and_context_reset():
    tid = obs.new_trace_id()
    assert tid.startswith("tr_") and len(tid) == 19
    sid = obs.new_span_id()
    assert sid.startswith("sp_") and len(sid) == 15
    with obs.trace_context(session_id="s1", user_id="u1") as active:
        assert active == obs.get_trace_id()
        assert obs.get_session_id() == "s1"
        assert obs.get_user_id() == "u1"
        assert obs.trace_headers() == {
            "X-Trace-Id": active, "X-Session-Id": "s1", "X-User-Id": "u1",
        }
        with obs.trace_identity(session_id="s2", user_id="u2"):
            assert obs.get_session_id() == "s2"
            assert obs.get_user_id() == "u2"
        assert obs.get_session_id() == "s1"
    assert obs.get_trace_id() is None
    assert obs.get_session_id() is None
    assert obs.get_user_id() is None
    assert obs.trace_headers() == {}


def test_span_is_noop_outside_trace(tmp_path, monkeypatch):
    log = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(log))
    with obs.trace_span("noop", kind="tool", component="tester", input={"a": 1}) as h:
        assert h.recording is False
        assert h.trace_id is None
    assert not log.exists()


def test_nested_spans_parent_child_and_records(tmp_path, monkeypatch):
    log = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(log))
    with obs.trace_context("tr_fixed", session_id="sess", user_id="u") as tid:
        assert tid == "tr_fixed"
        with obs.trace_span("outer", kind="agent", component="tester",
                            input={"q": "hi"}, attrs={"k": 1}) as outer:
            outer_id = outer.span_id
            with obs.trace_span("inner", kind="llm", component="tester",
                                input={"messages": []}, output={"content": "ok"},
                                attrs={"prompt_tokens": 3, "completion_tokens": 2}) as inner:
                inner.output = {"content": "done"}
                assert inner.parent_id == outer_id
            outer.output = {"answer": "done"}
    spans = obs.read_trace("tr_fixed", log)
    assert len(spans) == 2
    by_name = {s["name"]: s for s in spans}
    assert by_name["inner"]["parent_id"] == outer_id
    assert by_name["outer"]["parent_id"] is None
    assert by_name["inner"]["trace_id"] == "tr_fixed"
    assert by_name["inner"]["session_id"] == "sess"
    assert by_name["inner"]["user_id"] == "u"
    assert by_name["inner"]["output"] == {"content": "done"}
    assert by_name["inner"]["status"] == "ok"
    summary = obs.trace_summary(spans)
    assert summary["spans"] == 2
    assert summary["llm_calls"] == 1
    assert summary["total_tokens"] == 5
    assert summary["tools"] == 0


def test_span_exception_marks_error_and_reraises(tmp_path, monkeypatch):
    log = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(log))
    with obs.trace_context("tr_err"), pytest.raises(ValueError, match="boom"):
        with obs.trace_span("bad", kind="tool") as h:
            h.fail("partial")
            raise ValueError("boom")
    spans = obs.read_trace("tr_err", log)
    assert len(spans) == 1
    assert spans[0]["status"] == "error"
    assert "ValueError: boom" in spans[0]["error"]


def test_truncation_and_disable(tmp_path, monkeypatch):
    log = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(log))
    monkeypatch.setenv("TRACE_MAX_CHARS", "1000")
    with obs.trace_context("tr_clip"):
        with obs.trace_span("big", input={"text": "x" * 5000}) as h:
            h.output = "y" * 5000
    rec = obs.read_trace("tr_clip", log)[0]
    assert rec["input"]["_truncated"] is True
    assert len(rec["input"]["preview"]) == 1000
    assert rec["output"]["_truncated"] is True

    monkeypatch.setenv("TRACE_ENABLED", "0")
    with obs.trace_context("tr_off"):
        with obs.trace_span("skipped"):
            pass
    assert obs.read_trace("tr_off", log) == []


def test_summary_total_spans_multiple_roots(tmp_path, monkeypatch):
    spans = [
        {"trace_id": "t", "span_id": "a", "parent_id": None, "name": "root",
         "kind": "http", "component": "a", "started_at": "2026-01-01T00:00:00.000+08:00",
         "duration_ms": 100.0, "status": "ok", "attrs": {}},
        {"trace_id": "t", "span_id": "b", "parent_id": None, "name": "other-root",
         "kind": "http", "component": "b", "started_at": "2026-01-01T00:00:00.050+08:00",
         "duration_ms": 200.0, "status": "ok", "attrs": {}},
    ]
    summary = obs.trace_summary(spans)
    assert summary["total_ms"] == 250.0
    assert summary["slowest"]["name"] == "other-root"
    assert obs.trace_summary([])["spans"] == 0
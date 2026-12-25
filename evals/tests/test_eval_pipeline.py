"""End-to-end tests for run_eval.py and trace_cli.py using a local stub server."""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from evals import run_eval, trace_cli, trace_view


class StubState:
    def __init__(self, trace_log, llm_log):
        self.trace_log = trace_log
        self.llm_log = llm_log

    def append(self, path, record):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def respond(self, trace_id, question, session_id, user_id):
        refuse = "火星" in question
        answer = "资料中未提及" if refuse else "CORS 是跨源资源共享"
        span = {
            "trace_id": trace_id,
            "span_id": "sp_root",
            "parent_id": None,
            "name": "agent.run",
            "kind": "agent",
            "component": "stub",
            "started_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "duration_ms": 5.0,
            "status": "ok",
            "error": None,
            "input": {"question": question, "mode": "qa", "top_k": 3},
            "output": {"answer": answer},
            "attrs": {"route": "agent"},
            "session_id": session_id,
            "user_id": user_id,
        }
        self.append(self.trace_log, span)
        if not refuse:
            self.append(self.llm_log, {
                "trace_id": trace_id,
                "feature": "stub",
                "model": "deepseek-ai/DeepSeek-V3",
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "total_tokens": 150,
                "latency_ms": 2.0,
                "ok": True,
                "session_id": session_id,
                "user_id": user_id,
            })
        return {
            "answer": answer,
            "citations": [] if refuse else [1],
            "bad_citations": [],
            "refused": refuse,
            "route": "agent",
            "attempts": 1,
            "sources": [] if refuse else [1],
            "trace": [],
            "trace_id": trace_id,
        }


def _handler_for(state: StubState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # silence test server
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            trace_id = self.headers.get("X-Trace-Id") or "tr_stub"
            payload = state.respond(
                trace_id,
                body.get("question", ""),
                body.get("session_id", ""),
                body.get("user_id", ""),
            )
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return Handler


@pytest.fixture()
def stub_server(tmp_path):
    trace_log = tmp_path / "traces.jsonl"
    llm_log = tmp_path / "llm_calls.jsonl"
    state = StubState(trace_log, llm_log)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(
            url=f"http://127.0.0.1:{server.server_address[1]}",
            trace_log=trace_log,
            llm_log=llm_log,
            state=state,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _write_dataset(root, cases):
    root.mkdir(parents=True, exist_ok=True)
    ds = root / "tiny_v1.jsonl"
    ds.write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases),
        encoding="utf-8",
    )
    meta = {
        "version": "tiny",
        "count": len(cases),
        "sha256": hashlib.sha256(ds.read_bytes()).hexdigest(),
        "frozen": True,
        "categories": {c["category"]: 1 for c in cases},
    }
    (root / "tiny_v1.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return ds


CASES = [
    {"id": "fact-t1", "category": "fact", "question": "什么是 CORS？",
     "expect": "answer", "must_contain_keywords": ["跨源资源共享"]},
    {"id": "refuse-t1", "category": "refuse", "question": "火星天气如何？",
     "expect": "refuse", "must_contain_keywords": []},
]


def test_run_eval_outputs_metrics_trace_cost_and_bad_cases(tmp_path, stub_server):
    ds = _write_dataset(tmp_path / "ds", CASES)
    out = tmp_path / "run"
    rc = run_eval.main([
        "--dataset", str(ds), "--label", "stub", "--out-dir", str(out),
        "--base-url", stub_server.url, "--jwt", "test-token",
        "--trace-log", str(stub_server.trace_log),
        "--llm-log", str(stub_server.llm_log),
        "--no-html",
    ])
    assert rc == 0
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    m = metrics["metrics"]
    assert m["total"] == 2 and m["passed"] == 2
    assert m["completion_rate"] == 100.0
    assert m["by_category"]["fact"]["passed"] == 1
    assert m["by_category"]["refuse"]["passed"] == 1
    assert m["total_tokens"] == 150
    assert m["avg_tokens_per_task"] == 75.0
    assert m["llm_calls"] == 1
    assert m["avg_spans"] == 1.0
    assert m["cost_yuan"] == 0.0006
    assert m["refusal_accuracy"] == 100.0
    assert m["false_refusal_rate"] == 0.0
    assert m["bad_cases"] == 0
    rows = metrics["rows"]
    assert len(rows) == 2
    assert "spans" not in rows[0]
    assert rows[0]["trace_id"].startswith("tr_")
    assert rows[0]["usage_source"] == "llm_calls.jsonl"
    assert rows[0]["trace_spans"] == 1
    assert (out / "results.jsonl").exists()
    assert len((out / "results.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert (out / "report.md").exists()
    assert "任务完成率 | 100.0%" in (out / "report.md").read_text(encoding="utf-8")
    assert (out / "bad_cases.json").exists()


def test_run_eval_baseline_compare_marks_fixed(tmp_path, stub_server):
    ds = _write_dataset(tmp_path / "ds", CASES)
    out = tmp_path / "run2"
    base_dir = tmp_path / "baseline"
    base_dir.mkdir()
    base_rows = [
        {"id": "fact-t1", "passed": False, "failure_type": "answer_mismatch"},
        {"id": "refuse-t1", "passed": True, "failure_type": ""},
    ]
    (base_dir / "metrics.json").write_text(json.dumps({
        "metrics": {"completion_rate": 50.0, "passed": 1},
        "rows": base_rows,
    }, ensure_ascii=False), encoding="utf-8")
    rc = run_eval.main([
        "--dataset", str(ds), "--label", "after", "--out-dir", str(out),
        "--base-url", stub_server.url, "--jwt", "test-token",
        "--trace-log", str(stub_server.trace_log),
        "--llm-log", str(stub_server.llm_log),
        "--baseline", str(base_dir), "--no-html",
    ])
    assert rc == 0
    cmp = json.loads((out / "compare.json").read_text(encoding="utf-8"))
    assert cmp["fixed"] == ["fact-t1"]
    assert cmp["broken"] == []
    md = (out / "compare.md").read_text(encoding="utf-8")
    assert "修复（fail→pass）" in md and "提升" in md


def test_trace_cli_list_show_html_and_replay(tmp_path, stub_server, capsys, monkeypatch):
    trace_log = tmp_path / "traces.jsonl"
    spans = [
        {
            "trace_id": "tr_demo", "span_id": "sp_a", "parent_id": None,
            "name": "http.request", "kind": "http", "component": "interview_agent",
            "started_at": "2026-01-01T00:00:00.000+08:00", "duration_ms": 120.0,
            "status": "ok", "error": None,
            "input": {"question": "什么是 CORS？"}, "output": {"answer": "CORS 是跨源资源共享"},
            "attrs": {}, "session_id": "s1", "user_id": "u1",
        },
        {
            "trace_id": "tr_demo", "span_id": "sp_b", "parent_id": "sp_a",
            "name": "agent.run", "kind": "agent", "component": "agent_runtime",
            "started_at": "2026-01-01T00:00:00.010+08:00", "duration_ms": 100.0,
            "status": "ok", "error": None,
            "input": {"question": "什么是 CORS？", "mode": "qa", "top_k": 3},
            "output": {"answer": "CORS 是跨源资源共享"}, "attrs": {},
            "session_id": "s1", "user_id": "u1",
        },
        {
            "trace_id": "tr_demo", "span_id": "sp_c", "parent_id": "sp_b",
            "name": "tool.retrieve", "kind": "tool", "component": "agent_runtime",
            "started_at": "2026-01-01T00:00:00.020+08:00", "duration_ms": 40.0,
            "status": "error", "error": "ERROR: timeout",
            "input": {"args": {}}, "output": {"obs": "ERROR: timeout"}, "attrs": {},
            "session_id": "s1", "user_id": "u1",
        },
    ]
    trace_log.write_text("".join(json.dumps(s, ensure_ascii=False) + "\n" for s in spans),
                         encoding="utf-8")

    assert trace_cli.main(["--trace-log", str(trace_log), "list", "--limit", "5"]) == 0
    out = capsys.readouterr().out
    assert "tr_demo" in out and "http.request" in out

    assert trace_cli.main(["--trace-log", str(trace_log), "show",
                           "--trace-id", "tr_demo", "--full"]) == 0
    shown = capsys.readouterr().out
    assert "tool.retrieve" in shown and "ERROR: timeout" in shown
    assert "total=120.0ms" in shown

    html_path = tmp_path / "trace.html"
    assert trace_cli.main(["--trace-log", str(trace_log), "html",
                           "--trace-id", "tr_demo", "--out", str(html_path)]) == 0
    html = html_path.read_text(encoding="utf-8")
    assert "tool.retrieve" in html and "ERROR: timeout" in html
    assert "left:" in html and "width:" in html
    assert "http://" not in html.split("<body>")[0]  # no external stylesheet/CDN

    # Question replay against the stub server (agent.run input has the question)
    replay_out = tmp_path / "replay.json"
    assert trace_cli.main([
        "--trace-log", str(trace_log), "replay", "--trace-id", "tr_demo",
        "--base-url", stub_server.url, "--jwt", "test-token",
        "--out", str(replay_out),
    ]) == 0
    out = capsys.readouterr().out
    assert "回答一致：True" in out
    saved = json.loads(replay_out.read_text(encoding="utf-8"))
    assert saved["same"] is True
    assert saved["original_answer"] == saved["replayed_answer"]

    # LLM span replay with a fake ChatClient (no network/LLM cost)
    llm_trace = tmp_path / "llm_trace.jsonl"
    llm_span = {
        "trace_id": "tr_llm", "span_id": "sp_l", "parent_id": None,
        "name": "llm.call", "kind": "llm", "component": "agent_runtime",
        "started_at": "2026-01-01T00:00:01.000+08:00", "duration_ms": 10.0,
        "status": "ok", "error": None,
        "input": {"messages": [{"role": "user", "content": "hi"}],
                  "model": "deepseek-ai/DeepSeek-V3", "temperature": 0.0},
        "output": {"content": "hello"}, "attrs": {}, "session_id": "s", "user_id": "u",
    }
    llm_trace.write_text(json.dumps(llm_span, ensure_ascii=False) + "\n", encoding="utf-8")
    monkeypatch.setattr(
        "agent_runtime.llm.ChatClient",
        type("FakeClient", (), {
            "__init__": lambda self, *a, **k: None,
            "chat_result": lambda self, messages, temperature=0.0: SimpleNamespace(
                content="hello", latency_ms=1.2, usage={"total_tokens": 3}),
            "close": lambda self: None,
        }),
    )
    assert trace_cli.main(["--trace-log", str(llm_trace), "replay",
                           "--trace-id", "tr_llm", "--llm-span", "sp_l"]) == 0
    assert "完全一致：True" in capsys.readouterr().out


def test_trace_view_format_text_empty():
    assert "没有找到" in trace_view.format_text([])
    assert "没有找到" in trace_view.render_trace_html([])
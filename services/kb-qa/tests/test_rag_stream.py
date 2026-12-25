"""第九章：kb-qa API 层真实 SSE token 流式端点测试（不联网）。"""
import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from app.api import rag
from app.deps import get_current_tenant
from app.main import create_app
from app.services import generator


def _client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_tenant] = lambda: "1"
    return TestClient(app)


def _hits():
    return [{
        "chunk_id": "1:10:0",
        "text": "CORS 是跨域资源共享机制。",
        "score": 0.25,
        "meta": {"tenant_id": "1", "doc_id": "10", "chunk_index": 0},
    }]


def _parse_sse(text: str):
    events = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        lines = block.splitlines()
        name = next((ln[7:] for ln in lines if ln.startswith("event: ")), "")
        data = "\n".join(ln[6:] for ln in lines if ln.startswith("data: "))
        events.append((name, json.loads(data)))
    return events


def test_rag_stream_is_real_sse_with_tokens_and_done(monkeypatch):
    hits = _hits()
    monkeypatch.setattr(rag, "retrieve", lambda *args, **kwargs: hits)

    async def fake_stream(question, hits_arg):
        for piece in ("CORS ", "是跨域", "资源共享。[1]"):
            yield piece

    monkeypatch.setattr(rag, "stream_generate_async", fake_stream)

    resp = _client().post(
        "/api/v1/rag/stream",
        json={"question": "CORS 是什么", "top_k": 1},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers.get("cache-control") == "no-cache"
    assert resp.headers.get("x-accel-buffering") == "no"

    events = _parse_sse(resp.text)
    names = [name for name, _ in events]
    assert names[0] == "start"
    assert names[-1] == "done"
    assert names.count("token") == 3
    assert [data["text"] for name, data in events if name == "token"] == [
        "CORS ", "是跨域", "资源共享。[1]",
    ]

    start = events[0][1]
    assert start["n_hits"] == 1
    assert start["sources"] == [{"chunk_id": "1:10:0", "score": 0.25}]

    done = events[-1][1]
    assert done["answer"] == "CORS 是跨域资源共享。[1]"
    assert done["citations"] == [1]
    assert done["bad_citations"] == []
    assert done["sources"] == [{"chunk_id": "1:10:0", "score": 0.25}]
    assert isinstance(done["first_token_ms"], float)
    assert done["first_token_ms"] >= 0


def test_rag_stream_empty_hits_returns_404(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda *args, **kwargs: [])
    called = {"stream": False}

    async def should_not_stream(*args, **kwargs):
        called["stream"] = True
        yield ""

    monkeypatch.setattr(rag, "stream_generate_async", should_not_stream)
    resp = _client().post("/api/v1/rag/stream", json={"question": "unknown"})
    assert resp.status_code == 404
    assert called["stream"] is False


def test_rag_stream_forbids_tenant_override():
    resp = _client().post(
        "/api/v1/rag/stream",
        json={"question": "CORS", "tenant_id": "2"},
    )
    assert resp.status_code == 422


def test_rag_stream_error_event_is_redacted(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda *args, **kwargs: _hits())

    async def boom(question, hits_arg):
        raise RuntimeError("upstream failed sk-secret123456 Bearer abc.def.ghi")
        yield ""  # pragma: no cover

    monkeypatch.setattr(rag, "stream_generate_async", boom)
    resp = _client().post("/api/v1/rag/stream", json={"question": "CORS"})
    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    assert [name for name, _ in events] == ["start", "error"]
    message = events[-1][1]["message"]
    assert "sk-secret123456" not in message
    assert "abc.def.ghi" not in message
    assert "REDACTED" in message or "***" in message or "redacted" in message.lower()


def test_generator_stream_chat_parses_openai_sse_and_sets_stream_flag(
        monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_CALL_LOG", str(tmp_path / "llm_calls.jsonl"))
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        body = (
            'data: {"choices":[{"delta":{"content":"CORS "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"是跨域资源共享。[1]"}}]}\n\n'
            'data: [DONE]\n\n'
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=body.encode("utf-8"),
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = generator.ChatClient(
        base_url="http://mock.local/v1", model="mock-model",
        feature="generate", http_client=http,
    )
    pieces = list(client.stream_chat([{"role": "user", "content": "CORS"}]))
    assert captured["payload"]["stream"] is True
    assert pieces == ["CORS ", "是跨域资源共享。[1]"]


def test_stream_chat_async_spans_trace_context_without_cross_context_error(
        monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_CALL_LOG", str(tmp_path / "llm_calls.jsonl"))

    def handler(request: httpx.Request) -> httpx.Response:
        body = (
            'data: {"choices":[{"delta":{"content":"CORS "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"[1]"}}]}\n\n'
            'data: [DONE]\n\n'
        )
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"},
            content=body.encode("utf-8"),
        )

    client = generator.ChatClient(
        base_url="http://mock.local/v1", model="mock-model",
        feature="generate",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    async def collect():
        return [piece async for piece in client.stream_chat_async(
            [{"role": "user", "content": "CORS"}])]

    # 回归：sync stream_chat 的 trace_span ContextVar 必须同线程 enter/exit
    assert asyncio.run(collect()) == ["CORS ", "[1]"]


def test_stream_generate_async_uses_sync_stream_in_thread(monkeypatch):
    hits = _hits()

    class SyncStreamLLM:
        def __init__(self):
            self.messages = None

        def stream_chat(self, messages):
            self.messages = messages
            yield "CORS "
            yield "是跨域资源共享。[1]"

    llm = SyncStreamLLM()

    async def collect():
        out = []
        async for piece in generator.stream_generate_async("CORS 是什么", hits, llm=llm):
            out.append(piece)
        return out

    assert asyncio.run(collect()) == ["CORS ", "是跨域资源共享。[1]"]
    assert llm.messages is not None
    assert "<knowledge_data>" in llm.messages[-1]["content"]


def test_stream_generate_async_empty_hits_refuses_without_llm():
    called = {"chat": False}

    class LLM:
        def chat(self, messages):
            called["chat"] = True
            return "should not happen"

    async def collect():
        return [p async for p in generator.stream_generate_async("x", [], llm=LLM())]

    assert asyncio.run(collect()) == ["资料中未提及"]
    assert called["chat"] is False
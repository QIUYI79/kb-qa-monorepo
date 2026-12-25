import json

import pytest
from fastapi.testclient import TestClient

from agent_runtime import AgentResult
from interview_agent import server
from interview_agent.sessions import DEFAULT_KEY_PREFIX, SessionMemoryStore


class _DictRedis:
    def __init__(self):
        self.data = {}
        self.expires = {}

    def set(self, key, value, ex=None):
        self.data[key] = value
        self.expires[key] = ex
        return True

    def get(self, key):
        return self.data.get(key)

    def expire(self, key, seconds):
        self.expires[key] = seconds
        return key in self.data

    def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)
            self.expires.pop(key, None)
        return len(keys)

    def scan_iter(self, match=None):
        prefix = (match or "").rstrip("*")
        return iter([key for key in list(self.data) if key.startswith(prefix)])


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


@pytest.fixture(autouse=True)
def _clean_sessions():
    server.reset_sessions()
    yield
    server.reset_sessions()


def test_health_and_chat_page():
    client = TestClient(server.app)
    assert client.get("/health").json() == {"status": "ok"}
    page = client.get("/")
    assert page.status_code == 200
    assert "Interview Agent" in page.text
    assert "Agent" in page.text


def test_agent_chat_forwards_history_and_profile(monkeypatch):
    captured = {}

    async def fake_answer(question, token, **kwargs):
        captured.update({"question": question, "token": token, **kwargs})
        return AgentResult(
            answer="模拟面试回答 [1]",
            citations=[1],
            bad_citations=[],
            sources=[{"chunk_id": "1:10:0", "score": 0.25}],
            trace=[{"type": "step", "step": 1, "tool": "retrieve"}],
            attempts=1,
            refused=False,
            route="agent",
        )

    monkeypatch.setattr(server, "answer", fake_answer)
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat",
        json={
            "question": "请开始模拟面试",
            "jwt_token": "jwt-token",
            "history": [
                {"role": "user", "content": "上一轮问题"},
                {"role": "assistant", "content": "上一轮回答"},
            ],
            "mode": "mock",
            "role": "ai_agent",
            "resume": "熟悉 Python 与 FastAPI",
            "job_description": "负责 Agent 应用开发",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["answer"] == "模拟面试回答 [1]"
    assert body["citations"] == [1]
    assert body["route"] == "agent"
    assert captured["question"] == "请开始模拟面试"
    assert captured["token"] == "jwt-token"
    assert captured["mode"] == "mock"
    assert captured["role"] == "ai_agent"
    assert captured["resume"] == "熟悉 Python 与 FastAPI"
    assert captured["job_description"] == "负责 Agent 应用开发"
    assert captured["history"] == [
        {"role": "user", "content": "上一轮问题"},
        {"role": "assistant", "content": "上一轮回答"},
    ]


def test_agent_chat_requires_token():
    client = TestClient(server.app)
    response = client.post("/agent/chat", json={"question": "你好"})
    assert response.status_code == 422


def test_chat_stream_demo_returns_five_sse_events():
    client = TestClient(server.app)
    response = client.get("/chat/stream-demo")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.count("data:") == 5


@pytest.mark.parametrize("bad_question", ["   ", "？？？"])
def test_agent_chat_rejects_blank_or_punctuation_only_question(bad_question):
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat",
        json={"question": bad_question, "jwt_token": "jwt-token"},
    )
    assert response.status_code == 422


def test_agent_chat_reuses_server_session_memory(monkeypatch):
    captured = []
    memories = []

    async def fake_answer(question, token, **kwargs):
        memory = kwargs["session_memory"]
        memories.append(memory)
        captured.append({
            "question": question,
            "session_id": kwargs["session_id"],
            "history": [m["content"] for m in memory.to_messages()],
        })
        memory.append("user", question)
        memory.append("assistant", f"回答:{question}")
        return AgentResult(
            answer=f"回答:{question}",
            citations=[],
            bad_citations=[],
            sources=[],
            trace=[],
            attempts=1,
            refused=False,
            route="agent",
        )

    monkeypatch.setattr(server, "answer", fake_answer)
    client = TestClient(server.app)

    first = client.post(
        "/agent/chat",
        json={
            "question": "第一轮",
            "jwt_token": "jwt-token",
            "history": [
                {"role": "user", "content": "更早的问题"},
                {"role": "assistant", "content": "更早的回答"},
            ],
        },
    )
    assert first.status_code == 200, first.text
    session_id = first.json()["session_id"]
    assert session_id.startswith("sess_")

    second = client.post(
        "/agent/chat",
        json={"question": "第二轮", "jwt_token": "jwt-token", "session_id": session_id},
    )
    assert second.status_code == 200, second.text
    assert second.json()["session_id"] == session_id

    assert captured[0]["session_id"] == session_id
    assert captured[0]["history"] == ["更早的问题", "更早的回答"]
    assert captured[1]["history"] == [
        "更早的问题", "更早的回答", "第一轮", "回答:第一轮",
    ]
    assert memories[0] is memories[1]

    other = client.post(
        "/agent/chat",
        json={"question": "另一个会话", "jwt_token": "jwt-token", "session_id": "s-other"},
    )
    assert other.status_code == 200
    assert captured[2]["history"] == []
    assert memories[2] is not memories[0]


def test_agent_chat_persists_session_across_store_restart(monkeypatch):
    histories = []

    async def fake_answer(question, token, **kwargs):
        memory = kwargs["session_memory"]
        histories.append([m["content"] for m in memory.messages])
        memory.append("user", question)
        memory.append("assistant", f"回答:{question}")
        return AgentResult(
            answer=f"回答:{question}",
            citations=[],
            bad_citations=[],
            sources=[],
            trace=[],
            attempts=1,
            refused=False,
            route="agent",
        )

    monkeypatch.setattr(server, "answer", fake_answer)
    fake = _DictRedis()
    monkeypatch.setattr(server, "_sessions", SessionMemoryStore(redis_client=fake))
    client = TestClient(server.app)

    first = client.post(
        "/agent/chat",
        json={"question": "第一轮", "jwt_token": "jwt-token"},
    )
    assert first.status_code == 200, first.text
    sid = first.json()["session_id"]
    assert fake.expires[f"{DEFAULT_KEY_PREFIX}{sid}"] == 1800

    # 模拟进程重启：换一个新 store 实例，但连同一个 Redis
    monkeypatch.setattr(server, "_sessions", SessionMemoryStore(redis_client=fake))
    second = client.post(
        "/agent/chat",
        json={"question": "第二轮", "jwt_token": "jwt-token", "session_id": sid},
    )
    assert second.status_code == 200, second.text
    assert histories == [[], ["第一轮", "回答:第一轮"]]


def test_agent_chat_stream_persists_session_memory(monkeypatch):
    class SpyStore:
        def __init__(self):
            self.inner = SessionMemoryStore()
            self.saved = []

        def get_or_create(self, session_id, seed_messages=None):
            return self.inner.get_or_create(session_id, seed_messages=seed_messages)

        def save(self, session_id, memory):
            self.saved.append((session_id, [m["content"] for m in memory.messages]))
            self.inner.save(session_id, memory)

        def clear(self, session_id=None):
            self.inner.clear(session_id)

    spy = SpyStore()
    monkeypatch.setattr(server, "_sessions", spy)

    async def fake_answer(question, token, **kwargs):
        kwargs["session_memory"].append("user", question)
        kwargs["session_memory"].append("assistant", f"回答:{question}")
        return AgentResult(
            answer=f"回答:{question}",
            citations=[],
            bad_citations=[],
            sources=[],
            trace=[],
            attempts=1,
            refused=False,
            route="agent",
        )

    monkeypatch.setattr(server, "answer", fake_answer)
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat/stream",
        json={
            "question": "第一轮",
            "jwt_token": "jwt-token",
            "session_id": "sess_stream_save",
        },
    )
    assert response.status_code == 200, response.text
    assert spy.saved == [("sess_stream_save", ["第一轮", "回答:第一轮"])]


def test_agent_chat_stream_pushes_events_in_order(monkeypatch):
    captured = {}

    async def fake_answer(question, token, **kwargs):
        captured.update({"question": question, "token": token, **kwargs})
        bus = kwargs["event_bus"]
        assert bus is not None
        bus.publish("thinking", {"stage": "decide"}, step=1)
        bus.publish("tool_call", {"tool": "retrieve", "args": {"question": "CORS"}}, step=1)
        bus.publish("tool_result", {"tool": "retrieve", "ok": True, "obs": "CORS content"}, step=1)
        bus.publish("thinking", {"stage": "decide"}, step=2)
        bus.publish("final", {
            "answer": "CORS 是跨域资源共享。[1]",
            "citations": [1],
            "bad_citations": [],
            "sources": [{"chunk_id": "1:10:0", "score": 0.25}],
            "attempts": 1,
            "refused": False,
            "route": "agent",
            "stop_reason": "finished",
            "trace_id": "tr_test",
            "session_id": kwargs["session_id"],
            "trace": [{"type": "step", "step": 1, "tool": "retrieve"}],
        })
        return AgentResult(
            answer="CORS 是跨域资源共享。[1]",
            citations=[1],
            bad_citations=[],
            sources=[{"chunk_id": "1:10:0", "score": 0.25}],
            trace=[{"type": "step", "step": 1, "tool": "retrieve"}],
            attempts=1,
            refused=False,
            route="agent",
        )

    monkeypatch.setattr(server, "answer", fake_answer)
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat/stream",
        json={
            "question": "CORS 是什么",
            "jwt_token": "jwt-token",
            "mode": "qa",
            "session_id": "sess_stream_test",
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == [
        "thinking", "tool_call", "tool_result", "thinking", "final",
    ]
    assert events[1][1]["data"]["tool"] == "retrieve"
    assert events[2][1]["data"]["ok"] is True
    assert events[-1][1]["data"]["answer"] == "CORS 是跨域资源共享。[1]"
    assert events[-1][1]["data"]["session_id"] == "sess_stream_test"
    assert captured["event_bus"].closed
    assert captured["session_id"] == "sess_stream_test"
    # Stream endpoint shares the same server-side SessionMemory.
    assert captured["session_memory"].to_messages() == []


def test_agent_chat_stream_emits_error_event(monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("model timeout")

    monkeypatch.setattr(server, "answer", boom)
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat/stream",
        json={"question": "CORS 是什么", "jwt_token": "jwt-token"},
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["error"]
    assert events[0][1]["data"]["stage"] == "stream"
    assert "model timeout" in events[0][1]["data"]["message"]


def test_agent_chat_stream_validates_body():
    client = TestClient(server.app)
    response = client.post("/agent/chat/stream", json={"question": "你好"})
    assert response.status_code == 422


def test_chat_page_uses_stream_endpoint():
    page = TestClient(server.app).get("/")
    assert "/agent/chat/stream" in page.text


def test_agent_chat_returns_clarify_without_calling_answer(monkeypatch):
    async def should_not_call(*args, **kwargs):
        raise AssertionError("clarify 分支不应调用 answer/LLM")

    monkeypatch.setattr(server, "answer", should_not_call)
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat",
        json={"question": "帮我准备一下", "jwt_token": "jwt-token", "mode": "qa"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["route"] == "clarify"
    assert body["needs_clarification"] is True
    assert body["attempts"] == 0
    assert "目标岗位" in body["answer"]
    assert body["session_id"].startswith("sess_")


def test_agent_chat_mock_with_role_is_not_intercepted(monkeypatch):
    called = {}

    async def fake_answer(question, token, **kwargs):
        called["question"] = question
        return AgentResult(
            answer="第一题：请介绍 ReAct 流程。",
            citations=[],
            bad_citations=[],
            sources=[],
            trace=[],
            attempts=1,
            refused=False,
            route="agent",
        )

    monkeypatch.setattr(server, "answer", fake_answer)
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat",
        json={
            "question": "开始面试吧",
            "jwt_token": "jwt-token",
            "mode": "mock",
            "role": "AI 应用开发实习",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["route"] == "agent"
    assert body["needs_clarification"] is False
    assert called["question"] == "开始面试吧"


def test_agent_chat_stream_clarify_emits_thinking_and_final(monkeypatch):
    async def should_not_call(*args, **kwargs):
        raise AssertionError("clarify 分支不应调用 answer/LLM")

    monkeypatch.setattr(server, "answer", should_not_call)
    client = TestClient(server.app)
    response = client.post(
        "/agent/chat/stream",
        json={
            "question": "开始面试吧",
            "jwt_token": "jwt-token",
            "mode": "mock",
            "session_id": "sess_clarify",
        },
    )
    assert response.status_code == 200, response.text
    events = _parse_sse(response.text)
    assert [name for name, _ in events] == ["thinking", "final"]
    assert events[0][1]["data"]["stage"] == "clarify"
    final = events[-1][1]["data"]
    assert final["route"] == "clarify"
    assert final["needs_clarification"] is True
    assert "目标岗位" in final["answer"]
    assert final["session_id"] == "sess_clarify"
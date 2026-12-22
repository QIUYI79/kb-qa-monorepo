import pytest
from fastapi.testclient import TestClient

from agent_runtime import AgentResult
from interview_agent import server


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
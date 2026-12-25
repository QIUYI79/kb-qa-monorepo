import asyncio

from agent_runtime import EventBus
from agent_runtime.memory import SessionMemory
from interview_agent import agent


def test_business_agent_delegates_to_shared_runtime(monkeypatch):
    captured = {}

    async def fake_run(question, token, **kwargs):
        captured.update({"question": question, "token": token, **kwargs})
        return "ok"

    monkeypatch.setattr(agent, "run_rag_agent", fake_run)
    history = [{"role": "user", "content": "上一轮"}]
    memory = SessionMemory()
    bus = EventBus()
    result = asyncio.run(
        agent.answer(
            "Q", "jwt",
            base_url="http://kb",
            top_k=2,
            history=history,
            mode="mock",
            role="ai_agent",
            resume="Python 后端经历",
            job_description="Agent 开发实习 JD",
            session_memory=memory,
            event_bus=bus,
        )
    )
    assert result == "ok"
    assert captured["session_memory"] is memory
    assert captured["event_bus"] is bus
    assert captured["question"] == "Q"
    assert captured["token"] == "jwt"
    assert captured["base_url"] == "http://kb"
    assert captured["top_k"] == 2
    assert captured["history"] == history
    assert captured["context"]["agent"] == "interview_agent"
    assert captured["context"]["mode"] == "mock"
    assert captured["context"]["role"] == "ai_agent"
    assert captured["context"]["resume"] == "Python 后端经历"
    assert captured["context"]["job_description"] == "Agent 开发实习 JD"
    assert "模拟面试官" in captured["context"]["instructions"]
    assert captured["enable_fast_path"] is False
    assert captured["strict_rag"] is False
    assert captured["require_citations"] is False
    assert [tool.name for tool in captured["extra_tools"]] == [
        "pick_question", "score_answer"
    ]
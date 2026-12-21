import asyncio

from interview_agent import agent


def test_business_agent_delegates_to_shared_runtime(monkeypatch):
    captured = {}

    async def fake_run(question, token, **kwargs):
        captured.update({"question": question, "token": token, **kwargs})
        return "ok"

    monkeypatch.setattr(agent, "run_rag_agent", fake_run)
    result = asyncio.run(agent.answer("Q", "jwt", base_url="http://kb", top_k=2))
    assert result == "ok"
    assert captured["question"] == "Q"
    assert captured["token"] == "jwt"
    assert captured["base_url"] == "http://kb"
    assert captured["top_k"] == 2
    assert captured["context"]["agent"] == "interview_agent"
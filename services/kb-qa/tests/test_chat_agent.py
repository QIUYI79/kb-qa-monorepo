"""Online Agent verifier-loop tests with a scripted Agent runner."""
from app.agent.runtime import AgentState
from app.api import chat


def _install_scripted_runner(monkeypatch, answers):
    calls = []

    def fake_once(body, tenant, collected):
        calls.append((body.question, tenant))
        collected.append({"chunk_id": "1:doc:0", "score": 0.25})
        return AgentState(
            goal=body.question,
            tenant_id=tenant,
            answer=answers[len(calls) - 1],
            finished=True,
        )

    monkeypatch.setattr(chat, "_agent_once", fake_once)
    return calls


def test_agent_accepts_valid_answer_without_retry(monkeypatch):
    calls = _install_scripted_runner(monkeypatch, ["CORS 是机制[1]。"])
    result = chat._agent(chat.ChatIn(question="CORS 是什么", mode="agent"), "1")
    assert result.citations == [1]
    assert result.bad_citations == []
    assert len(calls) == 1


def test_agent_retries_bad_citation_then_accepts(monkeypatch):
    calls = _install_scripted_runner(monkeypatch, ["错误答案[99]", "正确答案[1]。"])
    result = chat._agent(chat.ChatIn(question="CORS 是什么", mode="agent"), "1")
    assert result.citations == [1]
    assert result.bad_citations == []
    assert len(calls) == 2
    assert "上一轮答案未通过校验" in calls[1][0]


def test_agent_returns_safe_refusal_after_retry_exhausted(monkeypatch):
    calls = _install_scripted_runner(monkeypatch, ["错误答案[99]", "仍然错误[88]"])
    result = chat._agent(chat.ChatIn(question="CORS 是什么", mode="agent"), "1")
    assert result.answer == chat.SAFE_REFUSAL
    assert result.citations == []
    assert result.bad_citations == []
    assert len(calls) == 2


def test_agent_refusal_is_not_retried(monkeypatch):
    calls = _install_scripted_runner(monkeypatch, ["资料中没有提及"])
    result = chat._agent(chat.ChatIn(question="CORS 是什么", mode="agent"), "1")
    assert result.answer == chat.SAFE_REFUSAL
    assert len(calls) == 1

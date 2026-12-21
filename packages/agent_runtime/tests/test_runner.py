import asyncio

from agent_runtime import runner


class FakeKbqaClient:
    def __init__(self, base_url=None, token=None):
        self.base_url = base_url
        self.token = token

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def retrieve(self, question, top_k=3):
        return {"hits": [{
            "chunk_id": "1:10:0",
            "text": "CORS content",
            "score": 0.25,
            "meta": {},
        }]}


def _install_fake(monkeypatch):
    monkeypatch.setattr(runner, "KbqaClient", FakeKbqaClient)


def test_runner_accepts_valid_answer(monkeypatch):
    _install_fake(monkeypatch)
    decisions = iter([
        {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}},
        {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    result = asyncio.run(runner.run_rag_agent("CORS", "jwt", decide_fn=decide))
    assert result.answer == "CORS 是跨域资源共享。[1]"
    assert result.citations == [1]
    assert result.sources == [{"chunk_id": "1:10:0", "score": 0.25}]
    assert result.attempts == 1


def test_runner_retries_once_then_refuses(monkeypatch):
    _install_fake(monkeypatch)

    async def decide(**kwargs):
        if kwargs["trace"]:
            return {"action": "finish", "answer": "没有引用的答案"}
        return {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}}

    result = asyncio.run(
        runner.run_rag_agent("CORS", "jwt", decide_fn=decide, max_verifier_retry=1)
    )
    assert result.refused
    assert result.answer == runner.SAFE_REFUSAL
    assert result.attempts == 2
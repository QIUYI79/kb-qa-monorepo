import asyncio

from agent_runtime import runner


class FakeKbqaClient:
    def __init__(self, base_url=None, token=None):
        self.base_url = base_url
        self.token = token
        self.retrieve_calls = 0
        self.rag_answer_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def retrieve(self, question, top_k=3):
        self.retrieve_calls += 1
        return {"hits": [{
            "chunk_id": "1:10:0",
            "text": "CORS content",
            "score": 0.25,
            "meta": {},
        }]}

    async def rag_answer(self, question, top_k=3):
        self.rag_answer_calls += 1
        return {
            "answer": "CORS 是跨域资源共享。[1]",
            "sources": [{"chunk_id": "1:10:0", "score": 0.25}],
        }


def _install_fake(monkeypatch):
    holder = {}

    def factory(base_url=None, token=None):
        client = FakeKbqaClient(base_url=base_url, token=token)
        holder["client"] = client
        return client

    monkeypatch.setattr(runner, "KbqaClient", factory)
    return holder


def test_runner_accepts_valid_answer(monkeypatch):
    _install_fake(monkeypatch)
    decisions = iter([
        {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}},
        {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    result = asyncio.run(
        runner.run_rag_agent(
            "CORS", "jwt", decide_fn=decide, enable_fast_path=False
        )
    )
    assert result.answer == "CORS 是跨域资源共享。[1]"
    assert result.citations == [1]
    assert result.sources == [{"chunk_id": "1:10:0", "score": 0.25}]
    assert result.attempts == 1
    assert result.route == "agent"


def test_runner_retries_once_then_refuses(monkeypatch):
    _install_fake(monkeypatch)

    async def decide(**kwargs):
        if kwargs["trace"]:
            return {"action": "finish", "answer": "没有引用的答案"}
        return {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}}

    result = asyncio.run(
        runner.run_rag_agent(
            "CORS", "jwt", decide_fn=decide,
            max_verifier_retry=1, enable_fast_path=False,
        )
    )
    assert result.refused
    assert result.answer == runner.SAFE_REFUSAL
    assert result.attempts == 2


def test_runner_fast_path_accepts_simple_question(monkeypatch):
    holder = _install_fake(monkeypatch)

    result = asyncio.run(runner.run_rag_agent("CORS 是什么", "jwt"))
    assert result.route == "fast"
    assert result.answer == "CORS 是跨域资源共享。[1]"
    assert result.citations == [1]
    assert result.attempts == 1
    assert holder["client"].rag_answer_calls == 1
    assert holder["client"].retrieve_calls == 0


def test_runner_history_forces_agent_loop_and_is_injected(monkeypatch):
    holder = _install_fake(monkeypatch)
    history = [{"role": "user", "content": "上一轮问题"},
               {"role": "assistant", "content": "上一轮回答"}]
    seen = {}

    async def decide(**kwargs):
        seen.update(kwargs)
        if not kwargs["trace"]:
            return {"action": "tool", "tool": "retrieve", "args": {"question": "它呢"}}
        return {"action": "finish", "answer": "它指的是 CORS。[1]"}

    result = asyncio.run(
        runner.run_rag_agent(
            "那它呢？", "jwt", history=history, decide_fn=decide,
            context={"agent": "interview_agent"},
        )
    )
    assert result.route == "agent"
    assert holder["client"].rag_answer_calls == 0
    assert seen["history"] == history
    assert seen["context"] == {"agent": "interview_agent"}


def test_runner_non_rag_mode_accepts_no_citation_answer(monkeypatch):
    _install_fake(monkeypatch)

    async def decide(**kwargs):
        return {"action": "finish", "answer": "请先做一个三分钟自我介绍。"}

    result = asyncio.run(
        runner.run_rag_agent(
            "开始模拟面试", "jwt",
            decide_fn=decide,
            enable_fast_path=False,
            strict_rag=False,
            require_citations=False,
            context={"mode": "mock"},
        )
    )
    assert not result.refused
    assert result.answer == "请先做一个三分钟自我介绍。"
    assert result.citations == []
    assert result.sources == []
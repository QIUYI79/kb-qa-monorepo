import asyncio
import json
from contextlib import asynccontextmanager

from mcp.types import CallToolResult, TextContent

from agent_runtime import runner


class FakeKbqaClient:
    def __init__(self, base_url=None, token=None):
        self.base_url = base_url
        self.token = token
        self.retrieve_calls = 0
        self.rag_answer_calls = 0
        self.whoami_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def whoami(self):
        self.whoami_calls += 1
        return {"user_id": 1, "username": "alice", "tenant_id": "1"}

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


class _FakeMCPSession:
    def __init__(self, seen):
        self.seen = seen

    async def call_tool(self, name, arguments):
        self.seen["mcp_call"] = (name, dict(arguments))
        payload = {"hits": [{
            "chunk_id": "9:doc:0",
            "text": "MCP 返回的 CORS 片段",
            "score": 0.9,
        }]}
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(payload))]
        )


def test_runner_mcp_enabled_uses_mcp_retrieve(monkeypatch):
    holder = _install_fake(monkeypatch)
    seen = {"entered": False, "exited": False}

    @asynccontextmanager
    async def fake_open_mcp_session(**kwargs):
        seen["entered"] = True
        yield _FakeMCPSession(seen)
        seen["exited"] = True

    monkeypatch.setattr(runner, "open_mcp_session", fake_open_mcp_session)
    decisions = iter([
        {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}},
        {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    result = asyncio.run(runner.run_rag_agent(
        "CORS", "jwt", decide_fn=decide, enable_fast_path=False, mcp_enabled=True,
    ))
    assert not result.refused
    assert result.sources == [{"chunk_id": "9:doc:0", "score": 0.9}]
    assert holder["client"].retrieve_calls == 0
    assert holder["client"].whoami_calls == 1
    assert seen["mcp_call"] == (
        "retrieve", {"question": "CORS", "tenant_id": "1", "top_k": 3},
    )
    assert seen["entered"] and seen["exited"]


def test_runner_mcp_enabled_via_env(monkeypatch):
    _install_fake(monkeypatch)
    seen = {}

    @asynccontextmanager
    async def fake_open_mcp_session(**kwargs):
        seen["entered"] = True
        yield _FakeMCPSession(seen)

    monkeypatch.setattr(runner, "open_mcp_session", fake_open_mcp_session)
    monkeypatch.setenv("MCP_ENABLED", "1")
    decisions = iter([
        {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}},
        {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    result = asyncio.run(runner.run_rag_agent(
        "CORS", "jwt", decide_fn=decide, enable_fast_path=False,
    ))
    assert not result.refused
    assert seen["entered"] is True


def test_runner_mcp_tenant_failure_falls_back_to_http(monkeypatch):
    class NoTenantClient(FakeKbqaClient):
        async def whoami(self):
            self.whoami_calls += 1
            return {"user_id": 1, "username": "alice", "tenant_id": None}

    holder = {}

    def factory(base_url=None, token=None):
        client = NoTenantClient(base_url=base_url, token=token)
        holder["client"] = client
        return client

    monkeypatch.setattr(runner, "KbqaClient", factory)

    def must_not_open(**kwargs):
        raise AssertionError("MCP session should not start without tenant")

    monkeypatch.setattr(runner, "open_mcp_session", must_not_open)
    decisions = iter([
        {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}},
        {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    result = asyncio.run(runner.run_rag_agent(
        "CORS", "jwt", decide_fn=decide, enable_fast_path=False, mcp_enabled=True,
    ))
    assert not result.refused
    assert holder["client"].whoami_calls == 1
    assert holder["client"].retrieve_calls == 1


def test_runner_mcp_start_failure_falls_back_to_http(monkeypatch):
    holder = _install_fake(monkeypatch)

    @asynccontextmanager
    async def broken_open_mcp_session(**kwargs):
        raise RuntimeError("spawn failed")
        yield  # pragma: no cover

    monkeypatch.setattr(runner, "open_mcp_session", broken_open_mcp_session)
    decisions = iter([
        {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}},
        {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    result = asyncio.run(runner.run_rag_agent(
        "CORS", "jwt", decide_fn=decide, enable_fast_path=False, mcp_enabled=True,
    ))
    assert not result.refused
    assert holder["client"].retrieve_calls == 1


def test_runner_publishes_full_event_sequence_and_final(monkeypatch):
    from agent_runtime.events import EventBus

    _install_fake(monkeypatch)
    decisions = iter([
        {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}},
        {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    bus = EventBus()
    result = asyncio.run(runner.run_rag_agent(
        "CORS", "jwt", decide_fn=decide, enable_fast_path=False,
        session_id="sess_test", event_bus=bus,
    ))
    assert not result.refused
    assert [e.type for e in bus.events] == [
        "thinking", "tool_call", "tool_result", "thinking", "final",
    ]
    final = bus.events[-1].data
    assert final["answer"] == result.answer
    assert final["citations"] == [1]
    assert final["route"] == "agent"
    assert final["session_id"] == "sess_test"
    assert final["trace_id"]


def test_runner_fast_path_publishes_thinking_and_final(monkeypatch):
    from agent_runtime.events import EventBus

    _install_fake(monkeypatch)
    bus = EventBus()
    result = asyncio.run(runner.run_rag_agent("CORS 是什么", "jwt", event_bus=bus))
    assert result.route == "fast"
    assert [e.type for e in bus.events] == ["thinking", "final"]
    assert bus.events[0].data["stage"] == "fast_path"
    assert bus.events[1].data["route"] == "fast"
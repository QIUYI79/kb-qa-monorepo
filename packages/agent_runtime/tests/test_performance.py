"""第九章：异步非阻塞、并发不互相阻塞、并行工具调用测试。"""
import asyncio
import json
import threading
import time

import httpx

from agent_runtime.llm import ChatClient, make_decide
from agent_runtime.runtime import Tool, ToolRegistry


def test_chat_result_async_runs_sync_http_in_threads(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_CALL_LOG", str(tmp_path / "llm_calls.jsonl"))
    state = {"active": 0, "max_active": 0}
    lock = threading.Lock()

    def handler(request: httpx.Request) -> httpx.Response:
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        time.sleep(0.15)
        with lock:
            state["active"] -= 1
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = ChatClient(http_client=http, backoff_base=0.0)

    async def run_two():
        t0 = time.perf_counter()
        results = await asyncio.gather(
            client.chat_result_async([{"role": "user", "content": "a"}]),
            client.chat_result_async([{"role": "user", "content": "b"}]),
        )
        return results, time.perf_counter() - t0

    results, elapsed = asyncio.run(run_two())
    assert [r.content for r in results] == ["ok", "ok"]
    assert state["max_active"] >= 2, "两个并发请求应在线程池中重叠执行"
    assert elapsed < 0.28, f"两个 0.15s 请求并发应明显小于串行 0.3s，实际 {elapsed:.3f}s"


def test_make_decide_with_sync_only_client_does_not_block_event_loop():
    state = {"active": 0, "max_active": 0}
    lock = threading.Lock()

    class SyncSlowChat:
        def chat(self, messages, **extra):
            with lock:
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
            time.sleep(0.15)
            with lock:
                state["active"] -= 1
            return json.dumps({"action": "finish", "answer": "ok"},
                              ensure_ascii=False)

    decide = make_decide(client=SyncSlowChat(), max_retry=0)

    async def run_two():
        t0 = time.perf_counter()
        results = await asyncio.gather(
            decide(goal="问题一", tools="retrieve: 检索", trace=[]),
            decide(goal="问题二", tools="retrieve: 检索", trace=[]),
        )
        return results, time.perf_counter() - t0

    results, elapsed = asyncio.run(run_two())
    assert [r["answer"] for r in results] == ["ok", "ok"]
    assert state["max_active"] >= 2, "同步假客户端也应通过线程池并发执行"
    assert elapsed < 0.28, f"两个 decide 并发耗时异常: {elapsed:.3f}s"


def _make_tools():
    state = {"active": 0, "max_active": 0}
    lock = threading.Lock()

    def mark_enter():
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])

    def mark_exit():
        with lock:
            state["active"] -= 1

    async def slow_a(value: int) -> dict:
        mark_enter()
        try:
            await asyncio.sleep(0.15)
        finally:
            mark_exit()
        return {"tool": "a", "value": value}

    async def slow_b(value: int) -> dict:
        mark_enter()
        try:
            await asyncio.sleep(0.15)
        finally:
            mark_exit()
        return {"tool": "b", "value": value}

    async def boom() -> dict:
        raise RuntimeError("boom")

    registry = ToolRegistry()
    registry.register(Tool("a", "tool a", {}, slow_a))
    registry.register(Tool("b", "tool b", {}, slow_b))
    registry.register(Tool("boom", "fails", {}, boom))
    return registry, state


def test_tool_registry_call_many_runs_in_parallel_and_preserves_order():
    registry, state = _make_tools()

    async def run():
        t0 = time.perf_counter()
        results = await registry.call_many([
            ("a", {"value": 1}),
            ("b", {"value": 2}),
        ])
        return results, time.perf_counter() - t0

    results, elapsed = asyncio.run(run())
    assert results == [
        json.dumps({"tool": "a", "value": 1}, ensure_ascii=False),
        json.dumps({"tool": "b", "value": 2}, ensure_ascii=False),
    ]
    assert state["max_active"] >= 2, "两个独立工具应并发执行"
    assert elapsed < 0.28, f"两个 0.15s 工具并行应明显小于串行 0.3s，实际 {elapsed:.3f}s"


def test_tool_registry_call_many_isolates_failures_and_unknown():
    registry, _ = _make_tools()

    results = asyncio.run(registry.call_many([
        ("boom", {}),
        ("b", {"value": 9}),
        ("missing", {}),
    ]))
    assert len(results) == 3
    assert results[0].startswith("ERROR: 工具 boom 失败")
    assert json.loads(results[1]) == {"tool": "b", "value": 9}
    assert results[2].startswith("ERROR: 未知工具 missing")


def test_tool_registry_call_many_timeout_is_per_call():
    registry, _ = _make_tools()

    results = asyncio.run(registry.call_many([
        ("a", {"value": 1}),
        ("b", {"value": 2}),
    ], timeout=0.05))
    assert results[0].startswith("ERROR: 工具 a 超时")
    assert results[1].startswith("ERROR: 工具 b 超时")


def test_tool_registry_call_many_empty():
    registry, _ = _make_tools()
    assert asyncio.run(registry.call_many([])) == []
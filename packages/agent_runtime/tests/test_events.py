import asyncio
import json

from agent_runtime.events import EventBus, encode_sse
from agent_runtime.runtime import AgentRuntime, AgentState, Tool, ToolRegistry


def _echo_tool():
    async def run(value: int) -> dict:
        return {"value": value}

    return Tool(
        name="echo",
        description="echo",
        schema={"type": "object", "properties": {"value": {"type": "integer"}}},
        fn=run,
    )


def test_event_bus_publish_subscribe_and_close():
    async def scenario():
        bus = EventBus()
        first = bus.subscribe()
        second = bus.subscribe()
        bus.publish("thinking", {"stage": "decide"}, step=1)
        bus.publish("final", {"answer": "ok"}, step=1)
        bus.close()
        assert bus.closed
        collected = []
        while True:
            item = await first.get()
            if item is None:
                break
            collected.append((item.type, item.step, item.data))
        leftover = await second.get()
        assert leftover.type == "thinking"
        assert collected == [
            ("thinking", 1, {"stage": "decide"}),
            ("final", 1, {"answer": "ok"}),
        ]
        # Later subscribers only get the close sentinel.
        late = bus.subscribe()
        assert await late.get() is None

    asyncio.run(scenario())


def test_encode_sse_has_event_and_json_data():
    bus = EventBus()
    event = bus.publish("tool_call", {"tool": "retrieve", "args": {"question": "CORS"}}, step=2)
    raw = encode_sse(event)
    assert raw.startswith("event: tool_call\ndata: ")
    assert raw.endswith("\n\n")
    line = raw.split("\n")[1]
    payload = json.loads(line[len("data: "):])
    assert payload["type"] == "tool_call"
    assert payload["step"] == 2
    assert payload["data"]["tool"] == "retrieve"


def test_runtime_emits_thinking_tool_call_tool_result_in_order():
    decisions = iter([
        {"action": "tool", "tool": "echo", "args": {"value": 7}, "thought": "先查"},
        {"action": "finish", "answer": "done"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    registry = ToolRegistry()
    registry.register(_echo_tool())
    bus = EventBus()
    state = asyncio.run(
        AgentRuntime(decide, registry, event_bus=bus).run(AgentState(goal="g"))
    )
    assert state.answer == "done"
    assert [e.type for e in bus.events] == [
        "thinking", "tool_call", "tool_result", "thinking",
    ]
    assert bus.events[0].step == 1
    assert bus.events[1].data["tool"] == "echo"
    assert bus.events[1].data["args"] == {"value": 7}
    assert bus.events[2].data["ok"] is True
    assert '"value": 7' in bus.events[2].data["obs"]
    assert bus.events[3].step == 2


def test_runtime_emits_error_when_decide_fails():
    async def decide(**kwargs):
        raise RuntimeError("llm down")

    bus = EventBus()
    state = asyncio.run(
        AgentRuntime(decide, ToolRegistry(), event_bus=bus).run(AgentState(goal="g"))
    )
    assert state.refused
    assert [e.type for e in bus.events] == ["thinking", "error"]
    assert "decide 失败" in bus.events[1].data["message"]
    assert "llm down" in bus.events[1].data["message"]
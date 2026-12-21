import asyncio

import pytest

from agent_runtime.runtime import AgentRuntime, AgentState, Tool, ToolRegistry


def _tool():
    async def run(value: int) -> dict:
        return {"value": value}

    return Tool(
        name="echo",
        description="echo",
        schema={"type": "object", "properties": {"value": {"type": "integer"}}},
        fn=run,
    )


def test_runtime_tool_then_finish():
    decisions = iter([
        {"action": "tool", "tool": "echo", "args": {"value": 7}},
        {"action": "finish", "answer": "done"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    registry = ToolRegistry()
    registry.register(_tool())
    state = asyncio.run(AgentRuntime(decide, registry).run(AgentState(goal="g")))
    assert state.answer == "done"
    assert state.finished
    assert state.trace[0]["obs"] == '{"value": 7}'


def test_runtime_unknown_action_is_backfilled():
    decisions = iter([
        {"action": "explode"},
        {"action": "finish", "answer": "recovered"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    state = asyncio.run(AgentRuntime(decide, ToolRegistry()).run(AgentState(goal="g")))
    assert state.answer == "recovered"
    assert "未知 action" in state.trace[0]["obs"]


def test_runtime_max_steps_refuses():
    async def decide(**kwargs):
        return {"action": "tool", "tool": "missing", "args": {}}

    state = asyncio.run(
        AgentRuntime(decide, ToolRegistry()).run(
            AgentState(goal="g", max_steps=2)
        )
    )
    assert state.refused
    assert not state.finished
    assert "可靠依据" in state.answer


def test_duplicate_tool_registration_fails():
    registry = ToolRegistry()
    registry.register(_tool())
    with pytest.raises(ValueError, match="重复注册"):
        registry.register(_tool())
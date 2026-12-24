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


def test_runtime_passes_context_and_history_to_decide():
    captured = {}

    async def decide(**kwargs):
        captured.update(kwargs)
        assert kwargs["context"] == {"agent": "interview_agent"}
        assert kwargs["history"] == [{"role": "user", "content": "上一轮"}]
        return {"action": "finish", "answer": "done"}

    state = asyncio.run(
        AgentRuntime(decide, ToolRegistry()).run(
            AgentState(
                goal="当前问题",
                context={"agent": "interview_agent"},
                history=[{"role": "user", "content": "上一轮"}],
            )
        )
    )
    assert state.answer == "done"
    assert captured["goal"] == "当前问题"


def test_runtime_decide_exception_refuses_instead_of_crashing():
    async def decide(**kwargs):
        raise RuntimeError("llm unavailable")

    state = asyncio.run(
        AgentRuntime(decide, ToolRegistry()).run(AgentState(goal="g"))
    )
    assert state.refused
    assert not state.finished
    assert "可靠依据" in state.answer
    assert state.trace[-1]["type"] == "error"


def test_tool_validation_error_is_backfilled_and_model_can_retry():
    from agent_runtime.tools import make_calc_tool

    decisions = iter([
        # 第一次类型传错：expression 必须是 string
        {"action": "tool", "tool": "calc", "args": {"expression": 123}},
        # 模型看到 ERROR 后改成正确参数
        {"action": "tool", "tool": "calc", "args": {"expression": "12*(3+4)"}},
        {"action": "finish", "answer": "84"},
    ])

    async def decide(**kwargs):
        return next(decisions)

    registry = ToolRegistry()
    registry.register(make_calc_tool())
    state = asyncio.run(
        AgentRuntime(decide, registry).run(AgentState(goal="算一下 12*(3+4)"))
    )
    assert "ERROR: 参数校验失败" in state.trace[0]["obs"]
    assert "84" in state.trace[1]["obs"]
    assert state.step == 3
    assert state.finished and state.stop_reason == "finished"


def test_extra_args_rejected_by_args_model():
    from agent_runtime.tools import make_calc_tool

    async def decide(**kwargs):
        return {
            "action": "tool", "tool": "calc",
            "args": {"expression": "1+1", "tenant_id": "2"},
        }

    registry = ToolRegistry()
    registry.register(make_calc_tool())
    state = asyncio.run(
        AgentRuntime(decide, registry, max_same_action=2).run(
            AgentState(goal="g", max_steps=2)
        )
    )
    assert "ERROR: 参数校验失败" in state.trace[0]["obs"]
    assert "Extra" in state.trace[0]["obs"]


def test_runtime_no_progress_exits_before_max_steps():
    async def decide(**kwargs):
        return {"action": "tool", "tool": "echo", "args": {"value": 1}}

    registry = ToolRegistry()
    registry.register(_tool())
    state = asyncio.run(
        AgentRuntime(decide, registry, max_same_action=3).run(
            AgentState(goal="g", max_steps=10)
        )
    )
    assert state.refused
    assert state.stop_reason == "no_progress"
    assert state.step == 3
    assert state.trace[-1]["type"] == "no_progress"
    assert "没有新进展" in state.answer


def test_runtime_max_steps_sets_stop_reason():
    async def decide(**kwargs):
        return {"action": "tool", "tool": "missing", "args": {}}

    state = asyncio.run(
        AgentRuntime(decide, ToolRegistry()).run(
            AgentState(goal="g", max_steps=2)
        )
    )
    assert state.stop_reason == "max_steps"
    assert state.refused
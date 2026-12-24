import asyncio

from agent_runtime.planning import parse_plan, run_plan_and_execute
from agent_runtime.runtime import Tool, ToolRegistry


def _add_tool(log):
    async def run(a: int, b: int) -> dict:
        log.append((a, b))
        return {"sum": a + b}

    return Tool(
        name="add",
        description="加法",
        schema={"type": "object", "properties": {
            "a": {"type": "integer"}, "b": {"type": "integer"},
        }, "required": ["a", "b"]},
        fn=run,
    )


def test_parse_plan_handles_json_and_numbered_lines():
    assert parse_plan('["a", "b", "c"]') == ["a", "b", "c"]
    assert parse_plan('{"steps": ["a", "b"]}') == ["a", "b"]
    assert parse_plan("1. 查 CORS\n2. 查 CSRF\n3. 对比") == ["查 CORS", "查 CSRF", "对比"]
    assert parse_plan(["x", "y"], max_steps=1) == ["x"]
    assert parse_plan("   ") == []


def test_plan_and_execute_runs_steps_in_order():
    log = []
    registry = ToolRegistry()
    registry.register(_add_tool(log))
    plans = iter([["算 1+2", "算 3+4"]])
    calls = []

    async def plan_fn(goal):
        return next(plans)

    async def decide(**kwargs):
        calls.append(kwargs["goal"])
        if not kwargs["trace"]:
            return {"action": "tool", "tool": "add", "args": {"a": 1, "b": 2}}
        return {"action": "finish", "answer": "3"}

    result = asyncio.run(run_plan_and_execute(
        "算两个加法", plan_fn, decide, registry,
    ))
    assert not result.refused
    assert result.answer == "3"
    assert result.plan == ["算 1+2", "算 3+4"]
    assert len(result.step_results) == 2
    assert all(step["ok"] for step in result.step_results)
    assert len(calls) == 4  # 每步：tool + finish
    assert log == [(1, 2), (1, 2)]


def test_plan_and_execute_replans_once_on_failure():
    log = []
    registry = ToolRegistry()
    registry.register(_add_tool(log))
    plan_prompts = []

    async def plan_fn(prompt):
        plan_prompts.append(prompt)
        if len(plan_prompts) == 1:
            return ["第一步", "会失败的第二步"]
        return ["修正后的第二步"]

    step_counter = {"n": 0}

    async def decide(**kwargs):
        step_counter["n"] += 1
        # 每步的第 2 次决策才 finish；第二步（step_counter 3/4）第一次直接拒答
        if "会失败" in kwargs["goal"]:
            return {"action": "finish", "answer": ""}
        if not kwargs["trace"]:
            return {"action": "tool", "tool": "add", "args": {"a": 2, "b": 3}}
        return {"action": "finish", "answer": "5"}

    result = asyncio.run(run_plan_and_execute(
        "目标", plan_fn, decide, registry, max_replans=1,
    ))
    assert not result.refused
    assert result.replans == 1
    assert result.answer == "5"
    assert "会失败的第二步" in plan_prompts[1]
    assert result.plan[-1] == "修正后的第二步"


def test_plan_and_execute_refuses_when_replan_exhausted():
    async def plan_fn(prompt):
        return ["失败步骤"]

    async def decide(**kwargs):
        return {"action": "finish", "answer": ""}

    result = asyncio.run(run_plan_and_execute(
        "目标", plan_fn, decide, ToolRegistry(), max_replans=0,
    ))
    assert result.refused
    assert "无法继续重规划" in result.answer
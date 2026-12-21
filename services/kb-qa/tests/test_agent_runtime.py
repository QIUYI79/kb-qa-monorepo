"""Agent 运行时测试。全部用假决策函数，不联网、不花 token、毫秒级。"""
import asyncio

from app.agent.runtime import AgentRuntime, AgentState, Tool, ToolRegistry


def _registry(fail_tool=False):
    reg = ToolRegistry()

    async def ok(question: str):
        return {"hits": [{"chunk_id": "1:1:0", "text": "CORS 是基于 HTTP 头的机制",
                          "score": 0.8}]}

    async def boom(question: str):
        raise RuntimeError("向量库连接失败")

    reg.register(Tool(name="retrieve", description="检索", schema={},
                      fn=boom if fail_tool else ok))
    return reg


def _scripted(decisions):
    seq = iter(decisions)

    async def _decide(goal, tools, trace):
        return next(seq)

    return _decide


def test_agent_calls_tool_then_finishes():
    """正常路径：先调 retrieve 再 finish，trace 记两步。"""
    dec = _scripted([
        {"thought": "先检索", "action": "tool", "tool": "retrieve",
         "args": {"question": "CORS 是什么"}},
        {"thought": "有依据", "action": "finish", "answer": "CORS 是…[1]"},
    ])
    st = asyncio.run(AgentRuntime(dec, _registry()).run(
        AgentState(goal="CORS 是什么", tenant_id="1")))
    assert st.finished and not st.refused
    assert st.answer.endswith("[1]")
    assert len(st.trace) == 2
    assert st.trace[0]["tool"] == "retrieve"


def test_tool_error_is_backfilled_not_raised():
    """★ 工具失败不抛异常，而是 ERROR 回填 —— Agent 自愈的基础。"""
    dec = _scripted([
        {"thought": "先检索", "action": "tool", "tool": "retrieve", "args": {"question": "?"}},
        {"thought": "工具挂了，拒答", "action": "finish", "answer": "抱歉，检索不可用。"},
    ])
    st = asyncio.run(AgentRuntime(dec, _registry(fail_tool=True)).run(
        AgentState(goal="x", tenant_id="1")))
    obs = st.trace[0]["obs"]
    assert obs.startswith("ERROR:")
    assert "向量库连接失败" in obs
    assert st.finished          # 循环没被异常打断


def test_max_steps_exhausted_refuses():
    """★ 步数耗尽必须拒答，绝不硬编答案。"""
    same = {"thought": "再查", "action": "tool", "tool": "retrieve", "args": {"question": "?"}}
    dec = _scripted([same] * 10)
    st = asyncio.run(AgentRuntime(dec, _registry()).run(
        AgentState(goal="x", tenant_id="1", max_steps=3)))
    assert st.refused is True
    assert st.step == 3
    assert "未能得到可靠依据" in st.answer


def test_unknown_action_backfilled_not_called_as_tool():
    """★ 非法 action：不猜、不当成工具调用，回填 ERROR 让模型自己纠正。"""
    dec = _scripted([
        {"thought": "想一想", "action": "think"},
        {"thought": "好了", "action": "finish", "answer": "done"},
    ])
    st = asyncio.run(AgentRuntime(dec, _registry()).run(
        AgentState(goal="x", tenant_id="1")))
    assert st.trace[0]["tool"] is None
    assert st.trace[0]["obs"].startswith("ERROR: 未知 action")
    assert st.finished and st.answer == "done"
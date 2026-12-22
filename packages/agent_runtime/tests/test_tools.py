import asyncio

from agent_runtime.runtime import ToolRegistry
from agent_runtime.tools import make_calc_tool, make_refuse_tool, make_retrieve_tool


class FakeKbqa:
    def __init__(self):
        self.calls = []

    async def retrieve(self, question, top_k=3):
        self.calls.append((question, top_k))
        return {"hits": [{
            "chunk_id": "1:10:0",
            "text": "CORS content",
            "score": 0.25,
            "meta": {},
        }]}


def test_retrieve_tool_calls_http_client_and_numbers_hits():
    client = FakeKbqa()
    collected = []
    tool = make_retrieve_tool(client, top_k=2, collected=collected)
    result = asyncio.run(tool.fn(question="CORS"))
    assert client.calls == [("CORS", 2)]
    assert result["hits"][0]["n"] == 1
    assert collected == [{"chunk_id": "1:10:0", "score": 0.25}]


def test_calc_tool_is_ast_restricted():
    tool = make_calc_tool()
    assert asyncio.run(tool.fn(expression="12*(3+4)")) == {"result": 84}


def test_refuse_tool_returns_explicit_refusal():
    assert asyncio.run(make_refuse_tool().fn(reason="no evidence")) == {
        "refused": True,
        "reason": "no evidence",
    }


def _registry_with_default_tools():
    registry = ToolRegistry()
    registry.register(make_retrieve_tool(FakeKbqa()))
    registry.register(make_calc_tool())
    registry.register(make_refuse_tool())
    return registry


def test_retrieve_question_wrong_type_returns_error_string():
    registry = _registry_with_default_tools()
    result = asyncio.run(registry.call("retrieve", {"question": 123}))
    assert result.startswith("ERROR: 参数校验失败")


def test_calc_expression_too_long_returns_error_string():
    registry = _registry_with_default_tools()
    result = asyncio.run(
        registry.call("calc", {"expression": "1+" * 100 + "1"})
    )
    assert result.startswith("ERROR: 参数校验失败")


def test_retrieve_empty_question_returns_error_string():
    registry = _registry_with_default_tools()
    result = asyncio.run(registry.call("retrieve", {"question": ""}))
    assert result.startswith("ERROR: 参数校验失败")
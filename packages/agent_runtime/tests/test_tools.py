import asyncio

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
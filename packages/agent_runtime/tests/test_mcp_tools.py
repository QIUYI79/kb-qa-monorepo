import asyncio
import json

from mcp.types import CallToolResult, TextContent

from agent_runtime.mcp_tools import make_mcp_retrieve_tool, open_mcp_session


class _FakeSession:
    def __init__(self):
        self.calls = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        payload = {"hits": [{
            "chunk_id": "1:doc:0",
            "text": "CORS 是基于 HTTP 头的机制",
            "score": 0.25,
        }]}
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(payload))]
        )


def test_mcp_retrieve_tool_hides_tenant_and_numbers_hits():
    session = _FakeSession()
    pool = []
    tool = make_mcp_retrieve_tool(session, "1", 3, pool)
    assert "tenant_id" not in tool.schema["properties"]
    assert tool.args_model is not None

    result = asyncio.run(tool.fn(question="CORS 是什么"))
    assert session.calls == [(
        "retrieve",
        {"question": "CORS 是什么", "tenant_id": "1", "top_k": 3},
    )]
    assert result["hits"][0]["n"] == 1
    assert result["hits"][0]["chunk_id"] == "1:doc:0"
    assert pool == [{"chunk_id": "1:doc:0", "score": 0.25}]


def test_mcp_retrieve_tool_rejects_empty_tenant():
    try:
        make_mcp_retrieve_tool(_FakeSession(), "", 3, [])
    except ValueError as exc:
        assert "tenant_id" in str(exc)
    else:
        raise AssertionError("empty tenant must be rejected")


def test_mcp_stdio_exposes_tool_resource_and_prompt():
    """真实 stdio 握手：工具 + 资源 + 提示词三类能力都能列出来。"""

    async def _run():
        async with open_mcp_session() as session:
            tools = await session.list_tools()
            resources = await session.list_resources()
            prompts = await session.list_prompts()
            return tools, resources, prompts

    tools, resources, prompts = asyncio.run(_run())
    names = [t.name for t in tools.tools]
    assert "retrieve" in names
    retrieve = next(t for t in tools.tools if t.name == "retrieve")
    assert "tenant_id" in retrieve.inputSchema["properties"]

    assert "kb://guide" in [str(r.uri) for r in resources.resources]
    assert "answer_style" in [p.name for p in prompts.prompts]
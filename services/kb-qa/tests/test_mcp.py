"""MCP server/client tests: no network, no paid model calls."""
import asyncio
import json

from mcp.types import CallToolResult, TextContent

from app.agent.mcp_client import make_mcp_retrieve_tool, open_mcp_session
from app.mcp.server import retrieve_knowledge


class _FakeEmbedder:
    def embed(self, text: str) -> list[float]:
        return [0.1, 0.2]


class _FakeStore:
    def __init__(self):
        self.calls = []

    def query(self, tenant_id, query_vector, top_k=3):
        self.calls.append((tenant_id, query_vector, top_k))
        return [{
            "chunk_id": f"{tenant_id}:doc:0",
            "text": "CORS 是基于 HTTP 头的机制",
            "score": 0.25,
            "meta": {"tenant_id": tenant_id},
        }]


def test_retrieve_knowledge_injects_tenant_and_top_k():
    store = _FakeStore()
    result = retrieve_knowledge(
        "CORS 是什么", "1", top_k=2,
        store=store, embedder=_FakeEmbedder(),
    )
    assert store.calls == [("1", [0.1, 0.2], 2)]
    assert result["hits"][0]["chunk_id"] == "1:doc:0"


def test_retrieve_knowledge_rejects_empty_tenant():
    try:
        retrieve_knowledge("x", "", store=_FakeStore(), embedder=_FakeEmbedder())
    except ValueError as exc:
        assert "tenant_id" in str(exc)
    else:
        raise AssertionError("empty tenant must be rejected")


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
    result = asyncio.run(tool.fn(question="CORS 是什么"))
    assert session.calls == [(
        "retrieve",
        {"question": "CORS 是什么", "tenant_id": "1", "top_k": 3},
    )]
    assert result["hits"][0]["n"] == 1
    assert pool == [{"chunk_id": "1:doc:0", "score": 0.25}]


def test_mcp_stdio_handshake_lists_retrieve_tool():
    """Real protocol smoke: spawn server, initialize, list tools."""
    async def _run():
        async with open_mcp_session() as session:
            return await session.list_tools()

    tools = asyncio.run(_run()).tools
    retrieve = next(t for t in tools if t.name == "retrieve")
    assert "tenant_id" in retrieve.inputSchema["properties"]
    assert "question" in retrieve.inputSchema["properties"]

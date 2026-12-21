"""MCP client adapters used by the Agent runtime.

The LLM only sees a `question` argument. `tenant_id` is injected here from the
authenticated request context, so the model cannot choose or override it.
"""
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import TextContent

from app.agent.runtime import Tool
from app.agent.tools import merge_numbered_hits

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def open_mcp_session():
    """Start `python -m app.mcp.server` and yield an initialized session."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mcp.server"],
        cwd=str(_PROJECT_ROOT),
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            yield session


def _payload(result: Any) -> dict:
    if getattr(result, "isError", False):
        texts = [c.text for c in result.content if isinstance(c, TextContent)]
        raise RuntimeError("MCP 工具执行失败: " + (" ".join(texts) or "unknown error"))

    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured

    texts = [c.text for c in result.content if isinstance(c, TextContent)]
    if not texts:
        raise RuntimeError("MCP 工具未返回文本结果")
    return json.loads(texts[0])


def make_mcp_retrieve_tool(session: ClientSession, tenant_id: str,
                           top_k: int, collected: list[dict]) -> Tool:
    """Wrap the remote MCP retrieve tool as a model-facing local Tool."""
    if not tenant_id:
        raise ValueError("tenant_id 不能为空")

    async def _run(question: str) -> dict:
        result = await session.call_tool(
            "retrieve",
            {"question": question, "tenant_id": tenant_id, "top_k": top_k},
        )
        payload = _payload(result)
        return {
            "hits": merge_numbered_hits(payload.get("hits", []), collected),
            "note": "引用时用 n 作为编号",
        }

    return Tool(
        name="retrieve",
        description="从企业知识库检索与问题相关的片段。回答知识类问题前必须先调用。",
        schema={
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
        },
        fn=_run,
    )


@asynccontextmanager
async def mcp_retrieve_tool(tenant_id: str, top_k: int,
                            collected: list[dict]):
    """Convenience context manager that owns the MCP session lifecycle."""
    async with open_mcp_session() as session:
        yield make_mcp_retrieve_tool(session, tenant_id, top_k, collected)

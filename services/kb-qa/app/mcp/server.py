"""MCP stdio server: expose knowledge-base retrieval as an MCP tool.

Run manually with:
    python -m app.mcp.server

The server is intentionally local/stdio. Tenant identity is supplied by the
trusted Agent client through a server-side closure, not by the LLM tool schema.
"""
from functools import lru_cache

from mcp.server.fastmcp import FastMCP

from app.core.vector_store import VectorStore
from app.services.embedder import RealEmbedder
from app.services.retriever import retrieve as retrieve_chunks


@lru_cache(maxsize=1)
def _get_store() -> VectorStore:
    return VectorStore(collection_name="kb_chunks_v2")


@lru_cache(maxsize=1)
def _get_embedder() -> RealEmbedder:
    return RealEmbedder()


def retrieve_knowledge(question: str, tenant_id: str, top_k: int = 3,
                       *, store=None, embedder=None) -> dict:
    """Retrieve raw chunks for one tenant.

    Kept as a plain function so tests can inject fakes without network calls.
    """
    if not question or not question.strip():
        raise ValueError("question 不能为空")
    if not tenant_id:
        raise ValueError("tenant_id 不能为空")
    if top_k < 1 or top_k > 10:
        raise ValueError("top_k 必须在 1..10 之间")

    store = store or _get_store()
    embedder = embedder or _get_embedder()
    hits = retrieve_chunks(question, str(tenant_id), embedder, store, top_k=top_k)
    return {"hits": hits}


def create_server(*, store=None, embedder=None) -> FastMCP:
    """Build an MCP server; dependencies are injectable for tests."""
    server = FastMCP("kb-qa-knowledge")

    @server.tool(description="从指定租户的企业知识库检索相关片段")
    def retrieve(question: str, tenant_id: str, top_k: int = 3) -> dict:
        return retrieve_knowledge(
            question, tenant_id, top_k, store=store, embedder=embedder
        )

    return server


def main() -> None:
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()

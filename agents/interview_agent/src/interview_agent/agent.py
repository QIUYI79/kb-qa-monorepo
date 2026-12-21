"""Interview Agent business logic.

The Agent only defines its own context and delegates runtime concerns to the
shared package. It does not know about Chroma, embeddings, tenants, or SQL.
"""
from agent_runtime import AgentResult, run_rag_agent


async def answer(
    question: str,
    token: str,
    *,
    base_url: str | None = None,
    top_k: int = 3,
) -> AgentResult:
    return await run_rag_agent(
        question,
        token,
        base_url=base_url,
        top_k=top_k,
        context={"agent": "interview_agent", "domain": "interview-preparation"},
    )
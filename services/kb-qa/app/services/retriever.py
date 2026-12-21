"""检索召回逻辑"""
"""retriever: 问题 → top-k 片段。只编排，不实现检索算法。"""
from app.core.vector_store import VectorStore
from app.services.embedder import Embedder


def retrieve(question: str, tenant_id: str, embedder: Embedder,
             store: VectorStore, top_k: int = 3) -> list[dict]:
    if not question or not question.strip():
        raise ValueError("question 不能为空")
    query_vector = embedder.embed(question)
    return store.query(tenant_id, query_vector, top_k=top_k)

"""retriever: 问题 → top-k 片段。只编排，不实现检索算法。

查询改写（QUERY_REWRITE=1）：口语问题改写成正式查询，原+改写各检索一次去重合并。
重排序（RERANK=1）：先宽召回 top-10，再用 reranker 精排到 top_k。
两个开关独立，方便评测做消融对比。
"""
from app.core.vector_store import VectorStore
from app.services.embedder import Embedder
from app.services.query_rewrite import enabled as rewrite_enabled
from app.services.query_rewrite import rewrite
from app.services.reranker import enabled as rerank_enabled
from app.services.reranker import rerank


def retrieve(question: str, tenant_id: str, embedder: Embedder,
             store: VectorStore, top_k: int = 3) -> list[dict]:
    if not question or not question.strip():
        raise ValueError("question 不能为空")
    recall_k = max(top_k, 10) if rerank_enabled() else top_k
    queries = [question]
    if rewrite_enabled():
        rewritten = rewrite(question)
        if rewritten and rewritten != question:
            queries.append(rewritten)
    merged: dict[str, dict] = {}
    for q in queries:
        for hit in store.query(tenant_id, embedder.embed(q), top_k=recall_k):
            key = hit.get("chunk_id") or hit.get("text", "")[:80]
            if key not in merged or hit.get("score", 9e9) < merged[key].get("score", 9e9):
                merged[key] = hit
    hits = sorted(merged.values(), key=lambda h: h.get("score", 9e9))
    if rerank_enabled():
        return rerank(question, hits, top_k=top_k)
    return hits[:top_k]

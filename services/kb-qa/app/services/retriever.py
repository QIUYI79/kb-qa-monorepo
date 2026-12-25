"""retriever: 问题 → top-k 片段。只编排，不实现检索算法。

开关（env，互相独立，方便评测做消融对比）：
- QUERY_REWRITE=1    口语问题改写成正式查询，原+改写各检索一次合并
- HYDE=1             LLM 写假想答案段落，作为额外 query 检索
- QUERY_DECOMPOSE=1  多跳/对比问题拆成子查询分别检索再合并
- HYBRID=1           向量 + BM25 两路召回，RRF 融合
- RERANK=1           宽召回 top-10，再用 reranker 精排到 top_k
- filters            等值元数据过滤（doc_type / doc_id…），租户始终由服务端注入
"""
import os

from app.core.trace import trace_span
from app.core.vector_store import VectorStore
from app.services.bm25 import BM25Index, rrf_fuse
from app.services.decompose import decompose, enabled as decompose_enabled
from app.services.embedder import Embedder
from app.services.query_rewrite import enabled as rewrite_enabled
from app.services.query_rewrite import hyde, hyde_enabled, rewrite
from app.services.reranker import enabled as rerank_enabled
from app.services.reranker import rerank
from app.services.retrieval_cache import make_cache_key, retrieval_cache


def hybrid_enabled() -> bool:
    return os.environ.get("HYBRID", "0") == "1"


def _matches(meta: dict, filters: dict | None) -> bool:
    if not filters:
        return True
    return all(
        str(meta.get(k)) == str(v)
        for k, v in filters.items()
        if k != "tenant_id" and v is not None
    )


def _vector_hits(queries: list[str], tenant_id: str, embedder: Embedder,
                 store: VectorStore, recall_k: int, filters: dict | None) -> list[dict]:
    merged: dict[str, dict] = {}
    for q in queries:
        vec = embedder.embed(q)
        if filters:
            hits = store.query(tenant_id, vec, top_k=recall_k, where=filters)
        else:
            hits = store.query(tenant_id, vec, top_k=recall_k)
        for hit in hits:
            key = hit.get("chunk_id") or hit.get("text", "")[:80]
            if key not in merged or hit.get("score", 9e9) < merged[key].get("score", 9e9):
                merged[key] = hit
    return sorted(merged.values(), key=lambda h: h.get("score", 9e9))


def _hybrid_hits(question: str, tenant_id: str, store: VectorStore,
                 vector_hits: list[dict], recall_k: int,
                 filters: dict | None) -> list[dict]:
    """向量 top-k + BM25 top-k → RRF 融合。BM25 需要租户的全部块。"""
    chunks = store.get_all(tenant_id)
    if filters:
        chunks = [c for c in chunks if _matches(c.get("meta") or {}, filters)]
    if not chunks:
        return vector_hits
    index = BM25Index([c["text"] for c in chunks])
    bm_ids = [chunks[i]["chunk_id"] for i, _ in index.search(question, k=recall_k)]
    vec_ids = [h["chunk_id"] for h in vector_hits[:recall_k] if h.get("chunk_id")]
    fused = rrf_fuse([vec_ids, bm_ids])

    by_id: dict[str, dict] = {h["chunk_id"]: h for h in vector_hits if h.get("chunk_id")}
    for c in chunks:
        cid = c["chunk_id"]
        if cid not in by_id:
            # BM25 独有命中：没有向量距离，用大 score 占位（最终顺序由 RRF 决定）
            by_id[cid] = {"chunk_id": cid, "text": c["text"], "score": 1e6,
                          "meta": c.get("meta") or {}}
    return [by_id[cid] for cid in fused if cid in by_id]


def retrieve(question: str, tenant_id: str, embedder: Embedder,
             store: VectorStore, top_k: int = 3,
             filters: dict | None = None, llm=None) -> list[dict]:
    if not question or not question.strip():
        raise ValueError("question 不能为空")
    if not tenant_id:
        raise ValueError("tenant_id 不能为空")
    cache_key = make_cache_key(tenant_id, question, top_k, filters)
    cached = retrieval_cache.get(cache_key)
    if cached is not None:
        with trace_span(
            "kb.retrieve",
            kind="retrieval",
            component="kb-qa",
            input={"question": question, "top_k": top_k,
                   "filters": filters, "tenant_id": str(tenant_id)},
            attrs={"top_k": top_k, "cache_hit": True},
        ) as span:
            span.output = {
                "hits": len(cached),
                "chunk_ids": [h.get("chunk_id") for h in cached[:10]],
                "cache_hit": True,
            }
            span.attrs.update({"hits": len(cached), "cache_hit": True})
            return cached
    with trace_span(
        "kb.retrieve",
        kind="retrieval",
        component="kb-qa",
        input={"question": question, "top_k": top_k,
               "filters": filters, "tenant_id": str(tenant_id)},
        attrs={"top_k": top_k, "cache_hit": False},
    ) as span:
        rerank_on = rerank_enabled()
        recall_k = max(top_k, 10) if (rerank_on or hybrid_enabled()) else top_k

        queries = [question]
        if rewrite_enabled():
            rewritten = rewrite(question, llm=llm)
            if rewritten and rewritten != question:
                queries.append(rewritten)
        if hyde_enabled():
            hypothetical = hyde(question, llm=llm)
            if hypothetical:
                queries.append(hypothetical)
        if decompose_enabled():
            for sub in decompose(question, llm=llm):
                if sub and sub not in queries:
                    queries.append(sub)

        hits = _vector_hits(queries, tenant_id, embedder, store, recall_k, filters)
        if hybrid_enabled():
            hits = _hybrid_hits(question, tenant_id, store, hits, recall_k, filters)
        if rerank_on:
            out = rerank(question, hits, top_k=top_k)
        else:
            out = hits[:top_k]
        span.output = {
            "hits": len(out),
            "chunk_ids": [h.get("chunk_id") for h in out[:10]],
            "top_score": out[0].get("score") if out else None,
            "queries": queries,
        }
        span.attrs.update({"hits": len(out), "queries": len(queries),
                           "rerank": bool(rerank_on), "hybrid": bool(hybrid_enabled()),
                           "cache_hit": False})
        retrieval_cache.set(cache_key, out)
        return out
"""3.5/3.6/3.7/3.11：retriever 集成测试（假 store/embedder，不联网）。"""
import pytest

from app.services import retriever as rt


class FakeEmbedder:
    def embed(self, text):
        return [float(len(text))]


class FakeStore:
    def __init__(self, hits=None, all_chunks=None):
        self.calls = []                       # (tenant, vec, top_k, where)
        self.hits = hits or {}                # vec(tuple) -> [hit...]
        self.all_chunks = all_chunks or []

    def query(self, tenant_id, vec, top_k=3, where=None):
        self.calls.append((tenant_id, tuple(vec), top_k, where))
        return list(self.hits.get(tuple(vec), []))

    def get_all(self, tenant_id):
        return list(self.all_chunks)


@pytest.fixture(autouse=True)
def _clean_flags(monkeypatch):
    # 这些用例只测检索算法本身，避免进程内检索缓存跨用例影响 store.calls
    monkeypatch.setenv("RETRIEVAL_CACHE_ENABLED", "0")
    for k in ("QUERY_REWRITE", "QUERY_REWRITE_ALL", "HYDE", "QUERY_DECOMPOSE",
              "QUERY_DECOMPOSE_ALL", "HYBRID", "RERANK"):
        monkeypatch.delenv(k, raising=False)


def _vec(text):
    return (float(len(text)),)


def test_retrieve_passes_filters_to_store_and_keeps_tenant():
    q = "CORS 是什么？"
    store = FakeStore(hits={_vec(q): [{"chunk_id": "c1", "text": "t", "score": 0.1,
                                       "meta": {"doc_id": "1", "chunk_index": 0}}]})
    hits = rt.retrieve(q, "7", FakeEmbedder(), store, top_k=3, filters={"doc_type": "md"})
    assert [h["chunk_id"] for h in hits] == ["c1"]
    tenant, vec, top_k, where = store.calls[0]
    assert tenant == "7" and where == {"doc_type": "md"} and top_k == 3


def test_retrieve_merges_rewrite_query_and_keeps_best_score(monkeypatch):
    monkeypatch.setenv("QUERY_REWRITE", "1")
    monkeypatch.setattr(rt, "rewrite", lambda q, llm=None: "CORS 的正式定义")
    q = "CORS 是啥"
    store = FakeStore(hits={
        _vec(q): [{"chunk_id": "c1", "text": "a", "score": 0.5, "meta": {}}],
        _vec("CORS 的正式定义"): [
            {"chunk_id": "c2", "text": "b", "score": 0.2, "meta": {}},
            {"chunk_id": "c1", "text": "a", "score": 0.6, "meta": {}},
        ],
    })
    hits = rt.retrieve(q, "1", FakeEmbedder(), store)
    assert len(store.calls) == 2                        # 原问题 + 改写各查一次
    assert [h["chunk_id"] for h in hits] == ["c2", "c1"]
    assert [h["score"] for h in hits] == [0.2, 0.5]     # c1 保留更小的 score


def test_retrieve_adds_hyde_query(monkeypatch):
    monkeypatch.setenv("HYDE", "1")
    monkeypatch.setattr(rt, "hyde", lambda q, llm=None: "假想答案文本")
    q = "CORS 是什么？"
    store = FakeStore(hits={
        _vec(q): [],
        _vec("假想答案文本"): [{"chunk_id": "c9", "text": "x", "score": 0.3, "meta": {}}],
    })
    hits = rt.retrieve(q, "1", FakeEmbedder(), store)
    assert [h["chunk_id"] for h in hits] == ["c9"]
    assert len(store.calls) == 2


def test_retrieve_with_decompose_merges_subqueries(monkeypatch):
    monkeypatch.setenv("QUERY_DECOMPOSE", "1")
    subs = ["CORS 的定义是什么", "CSRF 攻击的原理与防御"]
    monkeypatch.setattr(rt, "decompose", lambda q, llm=None: subs)
    q = "CORS 和 CSRF 有什么区别？"
    store = FakeStore(hits={
        _vec(q): [{"chunk_id": "c0", "text": "orig", "score": 0.9, "meta": {}}],
        _vec(subs[0]): [{"chunk_id": "c1", "text": "cors", "score": 0.3, "meta": {}}],
        _vec(subs[1]): [{"chunk_id": "c2", "text": "csrf", "score": 0.2, "meta": {}}],
    })
    hits = rt.retrieve(q, "1", FakeEmbedder(), store, top_k=3)
    assert len(store.calls) == 3                        # 原问题 + 2 个子查询
    assert {h["chunk_id"] for h in hits} == {"c0", "c1", "c2"}
    assert hits[0]["chunk_id"] == "c2"


def test_retrieve_hybrid_merges_bm25_and_vector(monkeypatch):
    monkeypatch.setenv("HYBRID", "1")
    q = "OPTIONS 预检请求"
    vec_hits = [{"chunk_id": "c1", "text": "CORS 是什么", "score": 0.1, "meta": {}}]
    store = FakeStore(
        hits={_vec(q): vec_hits},
        all_chunks=[
            {"chunk_id": "c1", "text": "CORS 是什么", "meta": {}},
            {"chunk_id": "c2", "text": "预检请求使用 OPTIONS 方法发起，Access-Control-Allow-Methods 列出允许的方法",
             "meta": {}},
        ],
    )
    hits = rt.retrieve(q, "1", FakeEmbedder(), store, top_k=2)
    assert {h["chunk_id"] for h in hits} == {"c1", "c2"}   # BM25 命中 c2 被融合进来
    assert next(h for h in hits if h["chunk_id"] == "c2")["text"].startswith("预检请求")


def test_retrieve_hybrid_respects_filters(monkeypatch):
    monkeypatch.setenv("HYBRID", "1")
    q = "OPTIONS 预检请求"
    store = FakeStore(
        hits={_vec(q): []},
        all_chunks=[
            {"chunk_id": "c2", "text": "预检请求使用 OPTIONS 方法", "meta": {"doc_type": "pdf"}},
            {"chunk_id": "c1", "text": "CORS 预检请求的简单说明", "meta": {"doc_type": "md"}},
        ],
    )
    hits = rt.retrieve(q, "1", FakeEmbedder(), store, top_k=2, filters={"doc_type": "md"})
    assert {h["chunk_id"] for h in hits} == {"c1"}       # pdf 的 c2 被过滤掉


def test_retrieve_respects_top_k():
    q = "abc"
    store = FakeStore(hits={_vec(q): [
        {"chunk_id": f"c{i}", "text": str(i), "score": float(i), "meta": {}} for i in range(5)
    ]})
    hits = rt.retrieve(q, "1", FakeEmbedder(), store, top_k=2)
    assert [h["chunk_id"] for h in hits] == ["c0", "c1"]
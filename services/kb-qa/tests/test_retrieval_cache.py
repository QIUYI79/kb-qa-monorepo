"""第九章：kb-qa 检索 TTL/LRU 缓存测试（不缓存 LLM 答案）。"""
import io
from types import SimpleNamespace

import pytest

from app.api import kb
from app.services import retrieval_cache as rc
from app.services import retriever as rt


@pytest.fixture(autouse=True)
def _reset_cache(monkeypatch):
    rc.invalidate_retrieval_cache()
    rc.retrieval_cache.clear_stats()
    monkeypatch.setenv("RETRIEVAL_CACHE_ENABLED", "1")
    monkeypatch.setenv("RETRIEVAL_CACHE_TTL", "60")
    monkeypatch.setenv("RETRIEVAL_CACHE_MAXSIZE", "256")
    for k in ("QUERY_REWRITE", "HYDE", "QUERY_DECOMPOSE", "HYBRID", "RERANK"):
        monkeypatch.delenv(k, raising=False)
    yield
    rc.invalidate_retrieval_cache()


class CountingEmbedder:
    def __init__(self):
        self.calls = 0

    def embed(self, text):
        self.calls += 1
        return [float(len(text))]


class CountingStore:
    def __init__(self):
        self.calls = 0

    def query(self, tenant_id, vec, top_k=3, where=None):
        self.calls += 1
        return [{
            "chunk_id": f"{tenant_id}:10:0",
            "text": "CORS 内容",
            "score": 0.2,
            "meta": {"tenant_id": tenant_id, "doc_id": "10", "chunk_index": 0},
        }]


def _q(text):
    return (float(len(text)),)


def test_make_cache_key_includes_tenant_question_top_k_filters():
    base = rc.make_cache_key("1", "CORS", 3, None)
    assert base != rc.make_cache_key("2", "CORS", 3, None)
    assert base != rc.make_cache_key("1", "CORS 是什么", 3, None)
    assert base != rc.make_cache_key("1", "CORS", 5, None)
    assert base != rc.make_cache_key("1", "CORS", 3, {"doc_type": "md"})
    # filters 顺序不同但内容相同，应命中同一个 key
    assert (rc.make_cache_key("1", "CORS", 3, {"a": "1", "b": "2"})
            == rc.make_cache_key("1", "CORS", 3, {"b": "2", "a": "1"}))


def test_retrieve_second_call_hits_cache_and_returns_independent_copy():
    embedder, store = CountingEmbedder(), CountingStore()
    first = rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2)
    second = rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2)

    assert store.calls == 1
    assert embedder.calls == 1
    assert first == second
    stats = rc.retrieval_cache.stats()
    assert stats["hits"] == 1
    assert stats["sets"] == 1

    # 调用方改返回值不能污染缓存内容
    second[0]["text"] = "mutated"
    third = rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2)
    assert third[0]["text"] == "CORS 内容"
    assert store.calls == 1


def test_different_tenant_top_k_and_filters_do_not_share_cache():
    embedder, store = CountingEmbedder(), CountingStore()
    rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2)
    rt.retrieve("CORS 是什么", "2", embedder, store, top_k=2)
    rt.retrieve("CORS 是什么", "1", embedder, store, top_k=3)
    rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2,
                filters={"doc_type": "md"})
    assert store.calls == 4
    assert rc.retrieval_cache.stats()["size"] == 4


def test_invalidate_clears_cache():
    embedder, store = CountingEmbedder(), CountingStore()
    rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2)
    rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2)
    assert store.calls == 1

    rc.invalidate_retrieval_cache()
    rt.retrieve("CORS 是什么", "1", embedder, store, top_k=2)
    assert store.calls == 2
    assert rc.retrieval_cache.stats()["size"] == 1


def test_ttl_expiry_with_fake_clock(monkeypatch):
    now = [100.0]
    cache = rc.RetrievalCache(clock=lambda: now[0])
    monkeypatch.setenv("RETRIEVAL_CACHE_TTL", "10")
    cache.set(("k",), [{"chunk_id": "c1"}])
    assert cache.get(("k",)) == [{"chunk_id": "c1"}]

    now[0] += 10.1
    assert cache.get(("k",)) is None
    assert cache.stats()["expirations"] == 1


def test_cache_is_bounded_lru(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_CACHE_MAXSIZE", "2")
    monkeypatch.setenv("RETRIEVAL_CACHE_TTL", "60")
    cache = rc.RetrievalCache()
    cache.set("a", 1)
    cache.set("b", 2)
    cache.get("a")          # 访问 a，使 b 成为最久未使用
    cache.set("c", 3)       # 淘汰 b
    assert cache.get("a") == 1
    assert cache.get("b") is None
    assert cache.get("c") == 3
    assert cache.stats()["evictions"] == 1


def test_cache_disabled_by_env(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_CACHE_ENABLED", "0")
    cache = rc.RetrievalCache()
    cache.set("a", 1)
    assert cache.get("a") is None
    assert cache.stats()["size"] == 0


def test_kb_upload_and_delete_invalidate_api_cache(monkeypatch, tmp_path):
    # 先在缓存里放一条（模拟之前检索过）
    rc.retrieval_cache.set(("1", "old", 3, ()), [{"chunk_id": "old"}])
    assert rc.retrieval_cache.stats()["size"] == 1

    monkeypatch.setattr(kb, "_FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(kb, "ingest_document",
                        SimpleNamespace(delay=lambda doc_id: None))

    class FakeUpload:
        filename = "notes.md"
        file = io.BytesIO(b"# hello\n\nCORS content")

    class FakeUploadDB:
        def __init__(self):
            self.doc = None
            self.task = None

        def scalar(self, stmt):
            return None

        def add(self, obj):
            if obj.__class__.__name__ == "Document":
                obj.id = 11
                self.doc = obj
            else:
                obj.id = 22
                self.task = obj

        def flush(self):
            pass

        def commit(self):
            pass

        def rollback(self):
            pass

    out = kb.upload(file=FakeUpload(), tenant="1", db=FakeUploadDB())
    assert out == {"doc_id": 11, "task_id": 22, "status": "accepted"}
    assert rc.retrieval_cache.stats()["size"] == 0

    # 删除路径同样清空
    rc.retrieval_cache.set(("1", "after", 3, ()), [{"chunk_id": "after"}])
    assert rc.retrieval_cache.stats()["size"] == 1
    monkeypatch.setattr(kb, "_get_store", lambda: SimpleNamespace(
        delete_doc=lambda tenant, doc_id: None))

    class FakeDeleteDB:
        def scalar(self, stmt):
            return SimpleNamespace(
                id=11, tenant_id=1,
                file_path=str(tmp_path / "missing-file.md"),
            )

        def execute(self, stmt):
            pass

        def delete(self, obj):
            pass

        def commit(self):
            pass

    kb.delete_document(11, tenant="1", db=FakeDeleteDB())
    assert rc.retrieval_cache.stats()["size"] == 0
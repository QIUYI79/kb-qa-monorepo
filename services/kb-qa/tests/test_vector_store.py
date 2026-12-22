"""只测两种「挂了就是事故」的情况。其余留到 12.23 补齐。"""
import subprocess
import sys

import pytest

from app.core.vector_store import VectorStore


@pytest.fixture
def store(request):
    import chromadb
    # 用例级独立集合：EphemeralClient 同进程共享内存库，
    # 不同用例共用集合会互相累加，断言里的 count 就没意义了
    return VectorStore(client=chromadb.EphemeralClient(),
                       collection_name=f"t_{request.node.name}")



def test_cross_tenant_isolation(store):
    """挂了 = 数据泄露。这是补丁① 的核心断言。"""
    store.add("t1", "d1", ["T1 机密"], [[0.1, 0.2, 0.3]])
    store.add("t2", "d2", ["T2 机密"], [[0.1, 0.2, 0.3]])

    hits = store.query("t1", [0.1, 0.2, 0.3], top_k=10)
    assert len(hits) == 1
    assert "T2" not in str([h["text"] for h in hits])


def test_query_without_tenant_raises(store):
    """挂了 = 将来有人漏传不报错，数据泄露且无感知。"""
    with pytest.raises(ValueError, match="tenant_id"):
        store.query("", [0.1, 0.2, 0.3])


def test_same_doc_id_different_tenant(store):
    """两个租户上传同名文件，不能互相覆盖（ID 必须带租户前缀）。"""
    store.add("1", "notes", ["A 的内容"], [[0.1, 0.2, 0.3]])
    store.add("2", "notes", ["B 的内容"], [[0.1, 0.2, 0.3]])

    assert store.count() == 2                      # 两条都在，没被静默丢弃
    hits = store.query("2", [0.1, 0.2, 0.3], top_k=10)
    assert len(hits) == 1
    assert hits[0]["text"] == "B 的内容"


def test_reingest_same_doc_replaces_old_chunks(store):
    """同租户重灌同一文档：应覆盖旧内容，且变短时不残留幽灵片段。"""
    store.add("1", "notes", ["旧0", "旧1"], [[0.1, 0.2, 0.3]] * 2)
    store.add("1", "notes", ["新0"], [[0.1, 0.2, 0.3]])

    assert store.count() == 1                      # 旧的两块被清掉
    hits = store.query("1", [0.1, 0.2, 0.3], top_k=10)
    assert hits[0]["text"] == "新0"


def test_query_recovers_after_worker_wrote_in_another_process(tmp_path, monkeypatch):
    """API 与 Celery worker 两个进程共用一个 chroma_db：worker 写入后，API 进程
    内存里的 HNSW 段状态过期，query 会抛 InternalError（Error finding id /
    Error creating hnsw segment reader）。query 应自动重置 client 重试一次并成功。
    """
    from chromadb.api.shared_system_client import SharedSystemClient
    from app.core import vector_store as vs

    monkeypatch.setattr(vs, "_DB_DIR", tmp_path / "chroma_db")
    vs._persistent_client.cache_clear()
    SharedSystemClient.clear_system_cache()
    try:
        store = vs.VectorStore(collection_name="t_stale")
        store.add("1", "d1", ["旧块"], [[0.1, 0.2, 0.3]])
        assert len(store.query("1", [0.1, 0.2, 0.3], top_k=5)) == 1   # 让本进程缓存住旧状态

        # 另一个进程（模拟 worker）往同一个 chroma_db 写一条
        code = (
            "import sys, chromadb\n"
            "c = chromadb.PersistentClient(path=sys.argv[1])\n"
            "coll = c.get_or_create_collection('t_stale')\n"
            "coll.upsert(ids=['1:d2:0'], documents=['新块'], embeddings=[[0.1, 0.2, 0.3]],\n"
            "            metadatas=[{'tenant_id': '1', 'doc_id': 'd2', 'chunk_index': 0}])\n"
            "print('written', coll.count())\n"
        )
        subprocess.run([sys.executable, "-c", code, str(tmp_path / "chroma_db")], check=True)

        # 不重置的话这里会 InternalError: Error finding id
        hits = store.query("1", [0.1, 0.2, 0.3], top_k=5)
        assert {h["text"] for h in hits} == {"旧块", "新块"}
    finally:
        # 清掉指向 tmp_path 的单例，别污染后面的用例
        vs._persistent_client.cache_clear()
        SharedSystemClient.clear_system_cache()
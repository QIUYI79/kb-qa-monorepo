"""只测两种「挂了就是事故」的情况。其余留到 12.23 补齐。"""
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
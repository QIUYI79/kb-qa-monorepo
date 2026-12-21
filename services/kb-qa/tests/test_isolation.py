"""越权隔离：挂了就是数据泄露。"""
import chromadb
import pytest

from app.core.vector_store import VectorStore


@pytest.fixture
def store():
    # 独立集合名：EphemeralClient 同进程共享内存库，撞名会让 add 静默失效
    return VectorStore(client=chromadb.EphemeralClient(),
                       collection_name="t_isolation")


def test_cross_tenant_isolation(store):
    store.add("1", "d1", ["A租户机密"], [[0.1, 0.2, 0.3]])
    store.add("2", "d2", ["B租户机密"], [[0.1, 0.2, 0.3]])
    hits = store.query("1", [0.1, 0.2, 0.3], top_k=10)
    assert len(hits) == 1
    assert "B租户" not in str([h["text"] for h in hits])

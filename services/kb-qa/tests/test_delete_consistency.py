"""第十章：文档删除后检索不再返回该文档（含检索缓存失效回归）。"""
from __future__ import annotations

import uuid

import chromadb
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import kb, rag
from app.core.vector_store import VectorStore
from app.db.models import Base, Document, Task, Tenant
from app.db.session import get_db
from app.deps import get_current_tenant
from app.main import create_app
from app.services.retrieval_cache import invalidate_retrieval_cache


class _FixedEmbedder:
    def embed(self, text):
        return [0.1, 0.2, 0.3]


@pytest.fixture(autouse=True)
def _clean_cache():
    invalidate_retrieval_cache()
    yield
    invalidate_retrieval_cache()


def test_deleted_document_disappears_from_retrieve_even_with_cache(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("RETRIEVAL_CACHE_ENABLED", "1")
    monkeypatch.setenv("RETRIEVAL_CACHE_TTL", "60")
    for key in ("QUERY_REWRITE", "HYDE", "QUERY_DECOMPOSE", "HYBRID", "RERANK"):
        monkeypatch.delenv(key, raising=False)
    invalidate_retrieval_cache()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = SessionLocal()
    db.add(Tenant(id=1, name="tenant-1"))
    doc_file = tmp_path / "cors.md"
    doc_file.write_text("# CORS\n\nCORS 是跨域资源共享。", encoding="utf-8")
    doc = Document(
        tenant_id=1,
        filename="cors.md",
        file_path=str(doc_file),
        md5="a" * 32,
        status="ready",
    )
    db.add(doc)
    db.flush()
    doc_id = doc.id
    db.add(Task(tenant_id=1, document_id=doc_id, type="ingest", status="SUCCESS"))
    db.commit()
    db.close()

    store = VectorStore(
        client=chromadb.EphemeralClient(),
        collection_name=f"t_delete_{uuid.uuid4().hex[:8]}",
    )
    store.add(
        "1", str(doc_id),
        ["CORS 是跨域资源共享，浏览器同源策略相关。"],
        [[0.1, 0.2, 0.3]],
    )
    monkeypatch.setattr(rag, "_get_store", lambda: store)
    monkeypatch.setattr(rag, "_get_embedder", lambda: _FixedEmbedder())
    monkeypatch.setattr(kb, "_get_store", lambda: store)

    app = create_app()
    app.dependency_overrides[get_current_tenant] = lambda: "1"

    def _override_db():
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    before = client.post("/api/v1/retrieve", json={"question": "CORS 是什么", "top_k": 5})
    assert before.status_code == 200, before.text
    before_hits = before.json()["hits"]
    assert [hit["chunk_id"] for hit in before_hits] == [f"1:{doc_id}:0"]

    # 第一次检索已进缓存；删除接口必须让缓存失效，否则下面会读到旧 hit
    deleted = client.delete(f"/api/documents/{doc_id}")
    assert deleted.status_code == 204, deleted.text
    assert deleted.content == b""
    assert not doc_file.exists()

    after = client.post("/api/v1/retrieve", json={"question": "CORS 是什么", "top_k": 5})
    assert after.status_code == 200, after.text
    assert after.json()["hits"] == []

    check = SessionLocal()
    try:
        assert check.scalar(select(Document).where(Document.id == doc_id)) is None
        assert check.scalars(select(Task).where(Task.document_id == doc_id)).all() == []
    finally:
        check.close()
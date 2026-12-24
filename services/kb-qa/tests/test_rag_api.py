"""Unit tests for the versioned RAG API without network or Chroma."""
from fastapi.testclient import TestClient

from app.api import rag
from app.deps import get_current_tenant
from app.main import create_app


def _client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_tenant] = lambda: "1"
    return TestClient(app)


def _hits():
    return [{
        "chunk_id": "1:10:0",
        "text": "CORS content",
        "score": 0.25,
        "meta": {"tenant_id": "1", "doc_id": "10", "chunk_index": 0},
    }]


def test_retrieve_returns_hits_and_forbids_tenant_override(monkeypatch):
    hits = _hits()
    monkeypatch.setattr(rag, "retrieve", lambda *args, **kwargs: hits)

    client = _client()
    resp = client.post("/api/v1/retrieve", json={"question": "CORS", "top_k": 1})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"hits": hits}

    forbidden = client.post(
        "/api/v1/retrieve",
        json={"question": "CORS", "top_k": 1, "tenant_id": "2"},
    )
    assert forbidden.status_code == 422


def test_rag_answer_maps_chat_shape(monkeypatch):
    hits = _hits()
    monkeypatch.setattr(rag, "retrieve", lambda *args, **kwargs: hits)
    monkeypatch.setattr(
        rag,
        "generate",
        lambda question, hits: {
            "answer": "CORS 是跨域资源共享。[1]",
            "citations": [1],
            "bad_citations": [],
        },
    )

    resp = _client().post("/api/v1/rag/answer", json={"question": "CORS"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["answer"] == "CORS 是跨域资源共享。[1]"
    assert body["citations"] == [1]
    assert body["bad_citations"] == []
    assert body["sources"] == [{"chunk_id": "1:10:0", "score": 0.25}]


def test_rag_answer_empty_hits_returns_404(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda *args, **kwargs: [])
    resp = _client().post("/api/v1/rag/answer", json={"question": "unknown"})
    assert resp.status_code == 404


def test_retrieve_api_passes_doc_type_and_doc_id_as_filters(monkeypatch):
    """3.7：RetrieveIn 的 doc_type/doc_id 组装成 filters 透传给 retrieve；不传 = None。"""
    seen = {}

    def fake_retrieve(question, tenant, embedder, store, top_k=3, filters=None, llm=None):
        seen["filters"] = filters
        return _hits()

    monkeypatch.setattr(rag, "retrieve", fake_retrieve)
    client = _client()

    resp = client.post("/api/v1/retrieve",
                       json={"question": "CORS", "doc_type": "md", "doc_id": "10"})
    assert resp.status_code == 200, resp.text
    assert seen["filters"] == {"doc_type": "md", "doc_id": "10"}

    resp = client.post("/api/v1/retrieve", json={"question": "CORS"})
    assert resp.status_code == 200, resp.text
    assert seen["filters"] is None

    # 字段超长 / 非法类型被 Pydantic 拦下
    bad = client.post("/api/v1/retrieve",
                      json={"question": "CORS", "doc_type": "x" * 17})
    assert bad.status_code == 422
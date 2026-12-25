"""Contract tests for the stable RAG boundary used by every business Agent."""
import pytest

pytestmark = pytest.mark.e2e

RETRIEVE_KEYS = {"hits"}
HIT_KEYS = {"chunk_id", "text", "score", "meta"}
ANSWER_KEYS = {"answer", "citations", "bad_citations", "sources"}
SOURCE_KEYS = {"chunk_id", "score"}


def test_openapi_declares_v1_rag_routes(api):
    spec = api.get("/openapi.json").json()
    assert "/api/v1/retrieve" in spec["paths"]
    assert "/api/v1/rag/answer" in spec["paths"]

    retrieve_in = spec["components"]["schemas"]["RetrieveIn"]["properties"]
    answer_in = spec["components"]["schemas"]["RagAnswerIn"]["properties"]
    required = {"question", "top_k"}
    allowed = required | {"doc_id", "doc_type"}  # 3.7 元数据过滤可选条件
    assert required <= set(retrieve_in) <= allowed
    assert required <= set(answer_in) <= allowed


def test_retrieve_contract(api, alice_headers):
    resp = api.post(
        "/api/v1/retrieve",
        json={"question": "CORS 是什么", "top_k": 2},
        headers=alice_headers,
    )
    if resp.status_code == 404:
        pytest.skip("alice knowledge base is empty")
    assert resp.status_code == 200, resp.text[:300]
    body = resp.json()
    assert set(body) == RETRIEVE_KEYS
    assert body["hits"]
    for hit in body["hits"]:
        assert set(hit) == HIT_KEYS
        assert isinstance(hit["chunk_id"], str)
        assert isinstance(hit["text"], str) and hit["text"]
        assert isinstance(hit["score"], (int, float))
        assert isinstance(hit["meta"], dict)


def test_rag_answer_contract(api, alice_headers):
    resp = api.post(
        "/api/v1/rag/answer",
        json={"question": "CORS 是什么", "top_k": 2},
        headers=alice_headers,
    )
    if resp.status_code == 404:
        pytest.skip("alice knowledge base is empty")
    assert resp.status_code == 200, resp.text[:300]
    body = resp.json()
    assert set(body) == ANSWER_KEYS
    assert isinstance(body["answer"], str) and body["answer"]
    assert isinstance(body["citations"], list)
    assert isinstance(body["bad_citations"], list)
    assert body["sources"]
    for source in body["sources"]:
        assert set(source) == SOURCE_KEYS


def test_tenant_id_is_not_part_of_public_contract(api, alice_headers):
    resp = api.post(
        "/api/v1/retrieve",
        json={"question": "CORS 是什么", "top_k": 2, "tenant_id": "999"},
        headers=alice_headers,
    )
    assert resp.status_code == 422, resp.text[:300]


def test_v1_routes_require_auth(api):
    assert api.post("/api/v1/retrieve", json={"question": "x"}).status_code == 401
    assert api.post("/api/v1/rag/answer", json={"question": "x"}).status_code == 401
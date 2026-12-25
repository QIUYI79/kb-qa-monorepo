"""Chapter 8 permission regression: tenant comes from auth, fail-closed."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.agent.tools import make_calc_tool, make_retrieve_tool
from app.api import rag
from app.deps import get_current_tenant, get_current_user
from app.main import create_app


class _User:
    def __init__(self, tenant_id):
        self.id = 1
        self.username = "alice"
        self.tenant_id = tenant_id


def test_current_tenant_missing_raises_503_fail_closed():
    with pytest.raises(HTTPException) as excinfo:
        get_current_tenant(user=_User(None))
    assert excinfo.value.status_code == 503


def test_rag_retrieve_uses_auth_tenant_and_rejects_body_tenant(monkeypatch):
    seen = {}

    def fake_retrieve(question, tenant, embedder, store, top_k=3, filters=None, llm=None):
        seen["tenant"] = tenant
        return [{
            "chunk_id": "7:10:0",
            "text": "CORS content",
            "score": 0.25,
            "meta": {"tenant_id": tenant, "doc_id": "10", "chunk_index": 0},
        }]

    monkeypatch.setattr(rag, "retrieve", fake_retrieve)
    app = create_app()
    app.dependency_overrides[get_current_tenant] = lambda: "7"
    client = TestClient(app)

    bad = client.post("/api/v1/retrieve",
                      json={"question": "CORS", "top_k": 1, "tenant_id": "2"})
    assert bad.status_code == 422
    assert "tenant" not in seen                       # 请求被拒绝前没有进入检索

    ok = client.post("/api/v1/retrieve", json={"question": "CORS", "top_k": 1})
    assert ok.status_code == 200, ok.text
    assert seen["tenant"] == "7"
    assert ok.json()["hits"][0]["meta"]["tenant_id"] == "7"


def test_rag_answer_rejects_body_tenant_override():
    app = create_app()
    app.dependency_overrides[get_current_tenant] = lambda: "7"
    resp = TestClient(app).post(
        "/api/v1/rag/answer", json={"question": "CORS", "tenant_id": "2"})
    assert resp.status_code == 422


def test_auth_me_returns_tenant_from_user_not_request():
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: _User(2)
    resp = TestClient(app).get("/api/auth/me")
    assert resp.status_code == 200
    assert resp.json()["tenant_id"] == "2"


def test_model_facing_tool_schema_has_no_tenant_parameter():
    retrieve = make_retrieve_tool(object(), object(), "7")
    calc = make_calc_tool()
    schema = retrieve.schema
    assert list(schema["properties"].keys()) == ["question"]
    assert "tenant" not in json.dumps(schema, ensure_ascii=False).lower()
    assert "tenant" not in json.dumps(calc.schema, ensure_ascii=False).lower()
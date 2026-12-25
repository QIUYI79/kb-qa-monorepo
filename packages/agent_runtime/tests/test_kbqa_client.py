import asyncio
import inspect
import json

import httpx
import pytest

from agent_runtime.kbqa_client import KbqaClient


def test_retrieve_uses_v1_route_and_bearer_token():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"hits": []})

    client = KbqaClient(
        base_url="http://kbqa.test",
        token="jwt-token",
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(client.retrieve("CORS", top_k=2))
    assert result == {"hits": []}
    assert seen == {
        "path": "/api/v1/retrieve",
        "auth": "Bearer jwt-token",
        "body": {"question": "CORS", "top_k": 2},
    }


def test_whoami_uses_current_token_and_returns_tenant():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={
            "user_id": 1, "username": "alice", "tenant_id": "1",
        })

    client = KbqaClient(
        base_url="http://kbqa.test",
        token="jwt-token",
        transport=httpx.MockTransport(handler),
    )
    assert asyncio.run(client.whoami())["tenant_id"] == "1"
    assert seen == {"path": "/api/auth/me", "auth": "Bearer jwt-token"}


def test_rag_answer_uses_v1_route():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/rag/answer"
        return httpx.Response(200, json={"answer": "ok"})

    client = KbqaClient(
        base_url="http://kbqa.test",
        token="jwt-token",
        transport=httpx.MockTransport(handler),
    )
    assert asyncio.run(client.rag_answer("CORS")) == {"answer": "ok"}


def test_http_error_is_not_silently_ignored():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    client = KbqaClient(
        base_url="http://kbqa.test",
        token="jwt-token",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(RuntimeError, match="500"):
        asyncio.run(client.retrieve("CORS"))


def test_token_is_required():
    with pytest.raises(ValueError, match="KB_QA_TOKEN"):
        KbqaClient(base_url="http://kbqa.test", token="")


def test_tenant_id_is_not_accepted_by_client_signature():
    assert "tenant_id" not in inspect.signature(KbqaClient.retrieve).parameters
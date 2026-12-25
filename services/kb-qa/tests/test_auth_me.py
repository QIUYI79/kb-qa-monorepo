"""Unit tests for /api/auth/me: tenant is derived server-side, never from body."""
from fastapi.testclient import TestClient

from app.deps import get_current_user
from app.main import create_app


class _User:
    id = 7
    username = "alice"
    tenant_id = 1


def test_me_returns_current_user_and_tenant():
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: _User()
    client = TestClient(app)

    resp = client.get("/api/auth/me")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"user_id": 7, "username": "alice", "tenant_id": "1"}


def test_me_returns_null_tenant_when_user_has_none():
    class _NoTenant:
        id = 8
        username = "newbie"
        tenant_id = None

    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: _NoTenant()
    client = TestClient(app)

    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    assert resp.json()["tenant_id"] is None


def test_me_requires_token():
    client = TestClient(create_app())
    resp = client.get("/api/auth/me")
    assert resp.status_code == 401
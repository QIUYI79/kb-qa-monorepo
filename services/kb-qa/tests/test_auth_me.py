"""Unit tests for /api/auth/me: tenant is derived server-side, never from body."""
import jwt
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.models import Base, Tenant, User
from app.db.session import get_db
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


def test_me_tenant_comes_from_jwt_user_record_not_query():
    """真实 JWT -> DB 用户记录 -> tenant；query/path 里的 tenant 参数不生效。"""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = SessionLocal()
    try:
        db.add_all([
            Tenant(id=1, name="tenant-1"),
            Tenant(id=2, name="tenant-2"),
            User(id=101, tenant_id=1, username="alice", password_hash="x", role="member"),
            User(id=102, tenant_id=2, username="bob", password_hash="x", role="member"),
        ])
        db.commit()
    finally:
        db.close()

    app = create_app()

    def _override_db():
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)
    token_a = create_access_token(101)
    token_b = create_access_token(102)

    payload = jwt.decode(token_a, options={"verify_signature": False})
    assert "tenant_id" not in payload and "tenant" not in payload

    resp_a = client.get(
        "/api/auth/me",
        params={"tenant_id": "2"},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert resp_a.status_code == 200, resp_a.text
    assert resp_a.json() == {"user_id": 101, "username": "alice", "tenant_id": "1"}

    resp_b = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert resp_b.status_code == 200, resp_b.text
    assert resp_b.json() == {"user_id": 102, "username": "bob", "tenant_id": "2"}
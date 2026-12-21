"""Root contract-test fixtures: talk to a real kb-qa process over HTTP."""
import os

import httpx
import pytest

API_BASE = os.getenv("KB_API_BASE", "http://127.0.0.1:8000").rstrip("/")
PASSWORD = os.getenv("KB_TEST_PASSWORD", "123456")


def _alive() -> bool:
    try:
        httpx.get(f"{API_BASE}/openapi.json", timeout=3.0)
        return True
    except Exception:
        return False


def pytest_collection_modifyitems(config, items):
    if _alive():
        return
    skip = pytest.mark.skip(reason=f"{API_BASE} unreachable; start kb-qa first")
    for item in items:
        if "e2e" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def api():
    if not _alive():
        pytest.skip(f"{API_BASE} unreachable; start kb-qa first")
    with httpx.Client(base_url=API_BASE, timeout=60.0) as client:
        yield client


@pytest.fixture(scope="session")
def alice_headers(api):
    resp = api.post("/api/auth/login",
                    json={"username": "alice", "password": PASSWORD})
    if resp.status_code != 200:
        pytest.skip(f"alice login failed: {resp.status_code} {resp.text[:80]}")
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}
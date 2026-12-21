
"""pytest 全局 fixture + e2e 自动 skip。

两层测试，别混：
- 单元层：各 test_*.py 自建内存 chroma / 临时 sqlite，不依赖网络，默认全跑
- e2e 层：test_api_e2e.py / test_isolation_api.py 打真实 uvicorn，靠 api_base / tokens

e2e 为什么不用 TestClient：
  TestClient 走同进程 ASGI，绕过真实 socket、线程池与进程级状态。
  越权这类问题恰容易藏在"真实进程"里（本次踩过：旧 uvicorn 被 Ctrl+C 打断后
  残留状态，chat 返回 500，TestClient 完全复现不出来）。

服务没起时的两层 skip，双保险、互不冲突：
  1) 收集期 pytest_collection_modifyitems：凡打了 e2e marker 的用例，探活失败整体 SKIP。
     好处——`pytest` 一把梭时 e2e 直接显示 SKIPPED；`-m "not e2e"` 还能在收集期就排除。
  2) fixture 期 api_base 内 pytest.skip：兜底——万一某用例依赖 api_base 却漏打 marker，
     也能优雅跳过，而不是抛 ConnectionError 报红。
"""
import os

import httpx
import pytest

API_BASE = os.getenv("KB_API_BASE", "http://127.0.0.1:8000")
_PASSWORD = os.getenv("KB_TEST_PASSWORD", "123456")
_PROBE_TIMEOUT = float(os.getenv("KB_PROBE_TIMEOUT", "3.0"))


def _service_alive(url: str = API_BASE, timeout: float = _PROBE_TIMEOUT) -> bool:
    """探活：拿到任意 HTTP 响应即视为服务在跑。

    404/500 也算"活着"——说明进程已起，接口问题应交给 e2e 去暴露，而不是 skip；
    只有连不上 / 超时才判定服务没起。
    """
    try:
        httpx.get(f"{url}/openapi.json", timeout=timeout)
        return True
    except Exception:
        return False


def pytest_collection_modifyitems(config, items):
    """收集期：服务没起时，给所有打了 e2e marker 的用例补 skip 标记。"""
    if _service_alive():
        return
    skip = pytest.mark.skip(
        reason=(f"{API_BASE} 不可达，跳过 e2e"
                f"（先起服务：uvicorn app.main:app --port 8000）")
    )
    for item in items:
        if "e2e" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def api_base() -> str:
    # fixture 期兜底 skip：未打 marker 却直接依赖本 fixture 的用例也能优雅跳过
    if not _service_alive():
        pytest.skip(f"{API_BASE} 不可达，跳过 e2e（先起 uvicorn 再跑）")
    return API_BASE


@pytest.fixture(scope="session")
def tokens(api_base: str) -> dict:
    """真实登录换 token。不要手搓假 token，否则测不到鉴权链路本身。"""
    out = {}
    with httpx.Client(base_url=api_base, timeout=30.0) as client:
        for user in ("alice", "bob"):
            r = client.post("/api/auth/login",
                            json={"username": user, "password": _PASSWORD})
            if r.status_code != 200:
                pytest.skip(f"登录 {user} 失败: {r.status_code} {r.text[:80]}")
            out[user] = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return out


@pytest.fixture(scope="session")
def api(api_base: str):
    with httpx.Client(base_url=api_base, timeout=60.0) as client:
        yield client

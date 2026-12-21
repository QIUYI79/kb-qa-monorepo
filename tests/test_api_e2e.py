"""e2e 冒烟：完整 HTTP 链路（路由 -> 检索 -> 生成 -> 返回）。

分工别混：
- 本文件只管"链路通不通、返回结构对不对"（冒烟）。
- 越权 / 数据隔离见 test_isolation_api.py，不在此重复。

文件顶部的 pytestmark 让本文件所有用例自动带上 e2e marker，
配合 conftest 的收集期探活：服务没起 -> 全部 SKIPPED，不会报红。
"""
import pytest

pytestmark = pytest.mark.e2e


def test_openapi_reachable(api):
    """服务在跑 + 路由已挂载。"""
    r = api.get("/openapi.json")
    assert r.status_code == 200


def test_login_returns_token(tokens):
    """alice / bob 都能换到真 token，说明鉴权链路通。"""
    assert set(tokens) >= {"alice", "bob"}
    for h in tokens.values():
        assert h["Authorization"].startswith("Bearer ")


@pytest.mark.parametrize("user", ["alice", "bob"])
def test_chat_e2e(api, tokens, user):
    """真实 HTTP 链路：/api/chat 返回契约规定的四个字段。"""
    r = api.post("/api/chat",
                 json={"question": "CORS 是什么", "top_k": 3},
                 headers=tokens[user])
    assert r.status_code == 200, r.text[:200]
    data = r.json()
    assert set(data) == {"answer", "citations", "bad_citations", "sources"}, data
    assert isinstance(data["answer"], str) and data["answer"]
    assert isinstance(data["citations"], list)
    assert isinstance(data["bad_citations"], list)
    assert isinstance(data["sources"], list) and data["sources"]


def test_chat_empty_question_422(api, tokens):
    """空 question 由 Pydantic 校验拦截，不能 500。"""
    r = api.post("/api/chat", json={"question": ""}, headers=tokens["alice"])
    assert r.status_code == 422, r.text[:200]


def test_chat_agent_mode_e2e(api, tokens):
    """显式强制 Agent 模式，覆盖 decide → MCP retrieve → finish → verifier。"""
    r = api.post(
        "/api/chat",
        json={
            "question": "CORS 和 CSRF 有什么区别？",
            "top_k": 3,
            "mode": "agent",
        },
        headers=tokens["alice"],
    )
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert set(body) == {"answer", "citations", "bad_citations", "sources"}
    assert body["answer"]
    assert body["sources"], "Agent 模式必须至少检索到一条来源"
    assert body["citations"], "Agent 模式必须给出可验证引用"
    assert body["bad_citations"] == []
    assert all(1 <= n <= len(body["sources"]) for n in body["citations"])

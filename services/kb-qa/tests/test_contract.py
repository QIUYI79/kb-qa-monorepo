"""契约测试：把设计文档 §1 承诺的字段钉死。

为什么字段集要硬编码，而不是从 openapi.json 动态读来自校验：
  动态读的话，代码改 schema → openapi 跟着改 → 测试跟着改 → 永远绿。
  那等于没测。写死之后任何字段增删都会红，逼你回头确认
  "设计文档要不要同步改、前端会不会挂"——这才叫契约。

两个方向都查：
  ① 实际响应的键 == 这里声明的键（运行时行为）
  ② openapi.json 声明的 properties == 这里声明的键（对外承诺）
  ① 抓代码偷偷加字段，② 抓 response_model 和设计文档脱节。
"""
import uuid

import pytest

pytestmark = pytest.mark.e2e

CHAT_KEYS = {"answer", "citations", "bad_citations", "sources"}
SOURCE_KEYS = {"chunk_id", "score"}
DOC_LIST_KEYS = {"items"}
DOC_ITEM_KEYS = {"doc_id", "filename", "status", "chunk_count", "created_at"}
TASK_KEYS = {"task_id", "status", "progress", "error", "retry_count"}


@pytest.fixture(scope="module")
def probe(api, tokens):
    """临时造一个文档 + 任务，供契约检查用，模块结束删掉。"""
    marker = uuid.uuid4().hex
    r = api.post(
        "/api/documents",
        headers=tokens["alice"],
        files={"file": (f"contract-{marker[:8]}.md",
                        b"# contract probe\n\ncontract-probe-only\n",
                        "text/markdown")},
    )
    assert r.status_code == 202, r.text
    payload = r.json()
    yield payload
    api.delete(f"/api/documents/{payload['doc_id']}", headers=tokens["alice"])


def test_chat_response_contract(api, tokens):
    r = api.post("/api/chat",
                 json={"question": "CORS 是什么", "top_k": 2},
                 headers=tokens["alice"])
    if r.status_code == 404:
        pytest.skip("alice 库为空，跳过 chat 契约")
    assert r.status_code == 200

    body = r.json()
    assert set(body) == CHAT_KEYS, f"chat 字段漂移: 多 {set(body) - CHAT_KEYS} 少 {CHAT_KEYS - set(body)}"
    assert isinstance(body["answer"], str) and body["answer"]
    assert isinstance(body["citations"], list)
    assert isinstance(body["bad_citations"], list)
    assert body["sources"], "sources 不该为空"

    for s in body["sources"]:
        assert set(s) == SOURCE_KEYS, f"source 字段漂移: {set(s)}"
        assert ":" in s["chunk_id"], f"chunk_id 不符合 tenant:doc:idx 格式: {s['chunk_id']}"
        assert isinstance(s["score"], (int, float))


def test_documents_list_contract(api, tokens, probe):
    r = api.get("/api/documents", headers=tokens["alice"])
    assert r.status_code == 200

    body = r.json()
    assert set(body) == DOC_LIST_KEYS, f"列表外层字段漂移: {set(body)}"
    assert body["items"], "刚上传过，items 不该为空"

    for item in body["items"]:
        assert set(item) == DOC_ITEM_KEYS, (
            f"列表项字段漂移: 多 {set(item) - DOC_ITEM_KEYS} 少 {DOC_ITEM_KEYS - set(item)}")
        assert isinstance(item["doc_id"], int)
        assert isinstance(item["chunk_count"], int) and item["chunk_count"] >= 0
        assert item["status"] in {"pending", "processing", "ready", "failed", "archived"}


def test_task_contract(api, tokens, probe):
    r = api.get(f"/api/tasks/{probe['task_id']}", headers=tokens["alice"])
    assert r.status_code == 200

    body = r.json()
    assert set(body) == TASK_KEYS, (
        f"task 字段漂移: 多 {set(body) - TASK_KEYS} 少 {TASK_KEYS - set(body)}")
    assert body["task_id"] == probe["task_id"]
    assert body["status"] in {"PENDING", "STARTED", "SUCCESS", "FAILURE"}
    assert isinstance(body["progress"], int) and 0 <= body["progress"] <= 100
    assert isinstance(body["retry_count"], int)


def test_delete_returns_204_without_body(api, tokens):
    """DELETE 成功后不该有响应体。有 body 会让某些 HTTP 客户端挂。"""
    marker = uuid.uuid4().hex
    created = api.post(
        "/api/documents",
        headers=tokens["alice"],
        files={"file": (f"del-{marker[:8]}.md", b"# delete me\n", "text/markdown")},
    )
    assert created.status_code == 202
    doc_id = created.json()["doc_id"]

    r = api.delete(f"/api/documents/{doc_id}", headers=tokens["alice"])
    assert r.status_code == 204, f"期望 204，实际 {r.status_code}"
    assert r.content == b"", f"204 不该有 body，实际 {r.content[:80]!r}"


def test_error_response_contract(api, tokens):
    """所有错误统一 {detail}，前端只写一套错误分支。"""
    r404 = api.get("/api/tasks/999999", headers=tokens["alice"])
    assert r404.status_code == 404
    assert set(r404.json()) == {"detail"}, f"404 body 结构漂移: {r404.json()}"

    r401 = api.get("/api/documents")
    assert r401.status_code == 401
    assert set(r401.json()) == {"detail"}, f"401 body 结构漂移: {r401.json()}"


def test_openapi_declares_same_fields(api):
    """对外 OpenAPI 文档必须和上面硬编码的字段集一致。"""
    spec = api.get("/openapi.json").json()
    schemas = spec["components"]["schemas"]

    assert set(schemas["ChatOut"]["properties"]) == CHAT_KEYS
    assert set(schemas["SourceOut"]["properties"]) == SOURCE_KEYS
    assert set(schemas["DocListOut"]["properties"]) == DOC_LIST_KEYS
    assert set(schemas["DocItem"]["properties"]) == DOC_ITEM_KEYS

    # task 的响应没有单独 response_model（直接返回 dict），所以查路由声明
    task_path = spec["paths"]["/api/tasks/{task_id}"]["get"]
    assert task_path["responses"]["200"]
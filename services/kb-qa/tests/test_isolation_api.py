"""越权矩阵：真实 HTTP 下逐个接口验证租户边界。

威胁模型很简单：token 换了人，服务端会不会因为"只查 id 忘了查 tenant"把别人数据给出去。
所以每一条都是「A 拿 B 的资源 id 去打 B 该被拒的接口」，而不是只测 happy path。

7 条覆盖 4 类入口 × 2 个方向：
  鉴权层  1) 无 token  2) 坏 token
  列表层  3) 列表只出自己的
  任务层  4) 跨租户查任务 404
  删除层  5) 跨租户删 404 且对方数据还在
  检索层  6) 跨租户提问，sources 前缀不得越界
  正向层  7) 自己查自己必须通（防"全 404 也算过"的假绿）
"""
import uuid

import pytest

pytestmark = pytest.mark.e2e

TENANT_OF = {"alice": "1", "bob": "2"}


@pytest.fixture(scope="module")
def alice_doc(api, tokens):
    """alice 上传一个专属文件，拿到 (doc_id, task_id)，用完删掉。

    自己造数据而不是依赖历史库：否则换个环境跑就红，红的原因还不是代码。
    文件内容带随机 marker，保证 md5 不会撞 409。
    """
    marker = uuid.uuid4().hex
    body = (f"# 越权矩阵测试用文件\n\n"
            f"isolation-marker {marker}\n\n"
            f"这段内容只应该被 alice 检索到。\n").encode("utf-8")
    r = api.post("/api/documents",
                 headers=tokens["alice"],
                 files={"file": (f"pytest-{marker[:8]}.md", body,
                                 "text/markdown")})
    assert r.status_code == 202, f"上传失败: {r.status_code} {r.text}"

    payload = r.json()
    yield payload["doc_id"], payload["task_id"]

    api.delete(f"/api/documents/{payload['doc_id']}",
               headers=tokens["alice"])


# ---------- 鉴权层 ----------

def test_01_no_token_rejected(api):
    """完全不带 token：401，不是 200 也不是 403。"""
    r = api.get("/api/documents")
    assert r.status_code == 401, f"期望 401，实际 {r.status_code}"


def test_02_bad_token_rejected(api):
    """签名坏的 token：401。防止"解析失败就放行"这类兜底 bug。"""
    r = api.get("/api/documents",
                headers={"Authorization": "Bearer not.a.real.token"})
    assert r.status_code == 401, f"期望 401，实际 {r.status_code}"


# ---------- 列表层 ----------

def test_03_list_only_own_docs(api, tokens, alice_doc):
    """两个租户拉列表，doc_id 集合不许有交集。"""
    a = api.get("/api/documents", headers=tokens["alice"])
    b = api.get("/api/documents", headers=tokens["bob"])
    assert a.status_code == 200 and b.status_code == 200

    a_ids = {d["doc_id"] for d in a.json()["items"]}
    b_ids = {d["doc_id"] for d in b.json()["items"]}

    leaked = a_ids & b_ids
    assert leaked == set(), f"文档列表交叉泄漏: {leaked}"

    # 正向兜底：alice 必须看得到刚传的那个（否则"两边都空"也能过）
    assert alice_doc[0] in a_ids, "alice 看不到自己刚上传的文档"
    assert alice_doc[0] not in b_ids, "bob 看到了 alice 的文档"


# ---------- 任务层 ----------

def test_04_task_cross_tenant_404(api, tokens, alice_doc):
    """bob 拿 alice 的任务 id：404（不是 403，不暴露资源存在性）。"""
    _, alice_task_id = alice_doc
    r = api.get(f"/api/tasks/{alice_task_id}", headers=tokens["bob"])
    assert r.status_code == 404, f"期望 404，实际 {r.status_code} {r.text[:120]}"


# ---------- 删除层 ----------

def test_05_delete_cross_tenant_404_and_data_survives(api, tokens, alice_doc):
    """bob 删 alice 的文档：404，且删完 alice 还能看到 —— 后者才是重点。"""
    alice_doc_id, _ = alice_doc
    r = api.delete(f"/api/documents/{alice_doc_id}", headers=tokens["bob"])
    assert r.status_code == 404, f"期望 404，实际 {r.status_code}"

    still = api.get("/api/documents", headers=tokens["alice"])
    assert still.status_code == 200
    ids = {d["doc_id"] for d in still.json()["items"]}
    assert alice_doc_id in ids, "bob 的删除把 alice 的文档删掉了"


# ---------- 检索层 ----------

def test_06_chat_sources_never_cross_tenant(api, tokens):
    """两边问同一个问题，各自 sources 的租户前缀必须是自己。

    这里刻意不查"答案对不对"——那是 RAG 质量，不是隔离。
    隔离只看一件事：拿到的 chunk 是谁的。
    """
    question = "CORS 是什么，怎么处理跨域"
    for user, expect in TENANT_OF.items():
        r = api.post("/api/chat",
                     json={"question": question, "top_k": 3},
                     headers=tokens[user])
        if r.status_code == 404:
            pytest.skip(f"{user} 的库为空，无法验证检索隔离")
        assert r.status_code == 200, f"{user} 提问异常: {r.text[:200]}"

        prefixes = {s["chunk_id"].split(":")[0] for s in r.json()["sources"]}
        assert prefixes == {expect}, (
            f"{user} 的 sources 越界: 期望 {{{expect}}}，实际 {prefixes}")


# ---------- 正向层 ----------

def test_07_own_resources_accessible(api, tokens, alice_doc):
    """自己查自己的任务必须通。没有这条，前面几条全写成"一律 404"也能过。"""
    doc_id, task_id = alice_doc

    r = api.get(f"/api/tasks/{task_id}", headers=tokens["alice"])
    assert r.status_code == 200, f"alice 查自己的任务失败: {r.text[:120]}"
    assert r.json()["task_id"] == task_id

    docs = api.get("/api/documents", headers=tokens["alice"]).json()["items"]
    mine = [d for d in docs if d["doc_id"] == doc_id]
    assert mine, "列表里找不到自己的文档"
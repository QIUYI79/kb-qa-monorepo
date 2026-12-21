"""阶段 3：双向隔离验证（修正版）。

断言两件事，缺一不可：
  ① 隔离层：sources 的 chunk_id 前缀必须全部是自己的 tenant_id
  ② 生成层：问对方文档的内容，答案必须是"资料中未提及"（证明没编造）

为什么不用 404 断言：
  向量检索只要自己库里有数据就会返回 top_k，不会 404。
  用 404 做断言是错误的设计，会得到"假红"。
"""
import httpx

BASE = "http://127.0.0.1:8000"
TENANT = {"alice": "1", "bob": "2"}
lines = []


def log(s: str) -> None:
    print(s, flush=True)
    lines.append(s)


client = httpx.Client(base_url=BASE, timeout=90)


def login(username: str) -> dict:
    r = client.post("/api/auth/login",
                    json={"username": username, "password": "123456"})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


ha = login("alice")
hb = login("bob")

# (谁, 头, 问题, 期望：答案是否应该"未提及")
cases = [
    ("alice", ha, "CORS 是什么，怎么处理跨域", False),
    ("bob",   hb, "CORS 是什么，怎么处理跨域", True),
    ("bob",   hb, "怎么创建和切换 git 分支",   False),
    ("alice", ha, "怎么创建和切换 git 分支",   True),
]

passed = 0
for who, headers, question, expect_refuse in cases:
    r = client.post("/api/chat",
                    json={"question": question, "top_k": 3},
                    headers=headers)
    if r.status_code != 200:
        log(f"[FAIL] {who} 问「{question[:12]}」: HTTP {r.status_code}")
        continue

    data = r.json()
    ids = [s["chunk_id"] for s in data["sources"]]
    prefixes = {cid.split(":")[0] for cid in ids}
    expect_prefix = {TENANT[who]}

    # 判据：答案以"资料中未提及"开头才算拒答。
    # 不能用 `"未提及" in answer`——正常回答里也可能出现"文中未提及"这种话术。
    refused = data["answer"].strip().startswith("资料中未提及")
    ok_prefix = prefixes == expect_prefix
    ok_refuse = refused == expect_refuse

    flag = "OK  " if (ok_prefix and ok_refuse) else "FAIL"
    if ok_prefix and ok_refuse:
        passed += 1

    log(f"[{flag}] {who} 问「{question[:12]}」")
    log(f"       状态 200 · sources={ids}")
    log(f"       前缀 {sorted(prefixes)} 期望 {sorted(expect_prefix)} -> {'对' if ok_prefix else '错'}")
    log(f"       答案开头「{data['answer'][:28]}」 · 拒答={refused} 期望={expect_refuse}"
        f" -> {'对' if ok_refuse else '错'}")

log(f"\n结果: {passed}/4 通过")

with open("logs/probe_result.txt", "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
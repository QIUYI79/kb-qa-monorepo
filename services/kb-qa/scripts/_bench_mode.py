"""12.17 对比实验：fast vs agent 的延迟与引用命中率。

口径（跑之前写死，跑完不改）：
- 30 题：20 单跳 + 10 多跳，gold 来自 tenant 1 的 53 个 CORS chunk
- 每题每模式跑 2 轮，第 0 轮 warmup 丢弃（排除冷启动）
- 延迟：client.post 发出到收到完整响应体的毫秒数（真实 HTTP）
- 命中：cited = {sources[n-1].chunk_id for n in citations}；hit = bool(cited & gold)
- 报 P50 / P95 / max；样本的 P95 是近似值，同时报 max 兜底
- verifier 离线调用：统计 accept / retry / refuse 分布
"""
import json
import time
from pathlib import Path

import httpx

from app.agent.router import is_simple
from app.agent.verifier import verify

BASE = "http://127.0.0.1:8000"
TIMEOUT = 120.0
TOP_K = 5
ROUNDS = 2

CASES = [
    # ---------- 单跳 8 条（is_simple == True） ----------
    {"q": "CORS 是什么？", "type": "single", "gold": ["1:1:1"]},
    {"q": "简单请求可以使用哪些 HTTP 方法？", "type": "single", "gold": ["1:1:12"]},
    {"q": "预检请求用哪个 HTTP 方法发起？", "type": "single", "gold": ["1:1:7"]},
    {"q": "Access-Control-Max-Age 的单位是什么？", "type": "single", "gold": ["1:1:45"]},
    {"q": "带身份凭证的请求能用通配符 * 吗？", "type": "single", "gold": ["1:1:28"]},
    {"q": "简单请求允许的 Content-Type 有哪三种？", "type": "single", "gold": ["1:1:14"]},
    {"q": "CORS 请求失败时，JavaScript 能知道具体错误原因吗？", "type": "single", "gold": ["1:1:8"]},
    {"q": "哪些场景需要使用 CORS？", "type": "single", "gold": ["1:1:5"]},
    # ---------- 多跳 4 条（is_simple == False） ----------
    {"q": "CORS 和 CSRF 有什么区别？", "type": "multi",
     "gold": ["1:1:1", "1:1:10"]},
    {"q": "简单请求和预检请求分别是什么，有什么区别？", "type": "multi",
     "gold": ["1:1:9", "1:1:28"]},
    {"q": "预检请求会携带哪些请求头，以及服务器会返回哪些响应头？", "type": "multi",
     "gold": ["1:1:40", "1:1:42"]},
    {"q": "Access-Control-Allow-Methods 和 Access-Control-Allow-Headers 各自的作用是什么？",
     "type": "multi", "gold": ["1:1:43", "1:1:44"]},
    # ---------- 单跳 12 条（12.18 扩充，is_simple == True） ----------
    {"q": "OPTIONS 方法的作用是什么？", "type": "single", "gold": ["1:1:39"]},
    {"q": "Access-Control-Allow-Origin 设为 * 表示什么？", "type": "single", "gold": ["1:1:26"]},
    {"q": "怎么把资源限制成只允许 https://foo.example 访问？", "type": "single", "gold": ["1:1:27"]},
    {"q": "预检请求的响应状态码是多少？", "type": "single", "gold": ["1:1:36"]},
    {"q": "Access-Control-Max-Age 的默认值是多少秒？", "type": "single", "gold": ["1:1:45"]},
    {"q": "哪些 Web 资源类型会因为跨源而需要 CORS？", "type": "single", "gold": ["1:1:5"]},
    {"q": "XMLHttpRequest 和 Fetch 遵循什么策略？", "type": "single", "gold": ["1:1:3"]},
    {"q": "CORS 请求失败后，具体错误去哪里查看？", "type": "single", "gold": ["1:1:8"]},
    {"q": "简单请求的动机和 CSRF 有什么关系？", "type": "single", "gold": ["1:1:10"]},
    {"q": "实际请求会带 Access-Control-Request-* 头吗？", "type": "single", "gold": ["1:1:32"]},
    {"q": "预检请求发生重定向时，浏览器表现如何？", "type": "single", "gold": ["1:1:52"]},
    {"q": "示例里哪个自定义请求标头导致需要预检？", "type": "single", "gold": ["1:1:31"]},
    # ---------- 多跳 6 条（12.18 扩充，is_simple == False） ----------
    {"q": "预检请求携带的 Access-Control-Request-* 头与实际请求携带的头有什么区别？",
     "type": "multi", "gold": ["1:1:35", "1:1:48"]},
    {"q": "Access-Control-Allow-Origin 什么时候可以用通配符 *，以及什么时候必须写明确值？",
     "type": "multi", "gold": ["1:1:26", "1:1:28"]},
    {"q": "简单请求对 HTTP 方法和 Content-Type 分别有什么限制？",
     "type": "multi", "gold": ["1:1:11", "1:1:14"]},
    {"q": "同源策略限制了什么，以及 CORS 如何放宽它？",
     "type": "multi", "gold": ["1:1:3", "1:1:4"]},
    {"q": "预检请求和实际请求谁先发，以及怎么减少预检次数？",
     "type": "multi", "gold": ["1:1:32", "1:1:45"]},
    {"q": "预检请求携带的 Access-Control-Request-* 两个头分别告知服务器什么？",
     "type": "multi", "gold": ["1:1:39", "1:1:40"]},
]


def _percentile(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))]


def check_case_classification():
    for case in CASES:
        simple = is_simple(case["q"])
        expect = case["type"] == "single"
        assert simple == expect, (
            f"分类不符: {case['q']!r} is_simple={simple} 期望 type={case['type']}")


def run_mode(client, headers, mode):
    lat, hit, recall, verdicts = [], [], [], []
    per_case = []
    for case in CASES:
        for r in range(ROUNDS):
            t0 = time.perf_counter()
            resp = client.post("/api/chat",
                               json={"question": case["q"], "top_k": TOP_K,
                                     "mode": mode},
                               headers=headers)
            dt = (time.perf_counter() - t0) * 1000
            if resp.status_code != 200:
                print("!!", mode, case["q"][:24], resp.status_code, resp.text[:160])
                continue
            if r == 0:
                continue                      # warmup 丢弃
            body = resp.json()
            retrieved = {s["chunk_id"] for s in body["sources"]}
            cited = {body["sources"][n - 1]["chunk_id"]
                     for n in body["citations"]
                     if 1 <= n <= len(body["sources"])}
            is_hit = bool(cited & set(case["gold"]))
            is_recall = bool(retrieved & set(case["gold"]))
            v = verify(body["answer"], body["citations"], body["bad_citations"],
                       len(body["sources"]), len(body["sources"]))
            lat.append(dt)
            hit.append(is_hit)
            recall.append(is_recall)
            verdicts.append(v.action)
            per_case.append({"q": case["q"], "type": case["type"], "ms": round(dt),
                             "hit": is_hit, "recall": is_recall,
                             "citations": body["citations"],
                             "cited": sorted(cited), "gold": case["gold"],
                             "verdict": v.action})
    summary = {
        "mode": mode,
        "n": len(lat),
        "p50_ms": round(_percentile(lat, 0.50)) if lat else None,
        "p95_ms": round(_percentile(lat, 0.95)) if lat else None,
        "max_ms": round(max(lat)) if lat else None,
        "avg_ms": round(sum(lat) / len(lat)) if lat else None,
        "hit_rate": round(sum(hit) / len(hit), 4) if hit else 0.0,
        "recall_rate": round(sum(recall) / len(recall), 4) if recall else 0.0,
        "verdicts": {k: verdicts.count(k) for k in ("accept", "retry", "refuse")},
        "cases": per_case,
    }
    return summary


def main():
    check_case_classification()
    with httpx.Client(base_url=BASE, timeout=TIMEOUT) as c:
        token = c.post("/api/auth/login",
                       json={"username": "alice", "password": "123456"}
                       ).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        results = {}
        for mode in ("fast", "agent"):
            results[mode] = run_mode(c, headers, mode)

    f, a = results["fast"], results["agent"]
    print(f"fast : n={f['n']} P50={f['p50_ms']}ms P95={f['p95_ms']}ms "
          f"max={f['max_ms']}ms hit={f['hit_rate']*100:.1f}% "
          f"recall={f['recall_rate']*100:.1f}% {f['verdicts']}")
    print(f"agent: n={a['n']} P50={a['p50_ms']}ms P95={a['p95_ms']}ms "
          f"max={a['max_ms']}ms hit={a['hit_rate']*100:.1f}% "
          f"recall={a['recall_rate']*100:.1f}% {a['verdicts']}")
    x = round(a["p50_ms"] / f["p50_ms"], 2)
    y = round((a["hit_rate"] - f["hit_rate"]) * 100, 2)
    print(f"X (agent_P50 / fast_P50) = {x}")
    print(f"Y (agent_hit - fast_hit) = {y} 个百分点")

    out = Path("logs") / "bench-1218.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"fast": f, "agent": a, "X": x, "Y": y},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved:", out)


if __name__ == "__main__":
    main()
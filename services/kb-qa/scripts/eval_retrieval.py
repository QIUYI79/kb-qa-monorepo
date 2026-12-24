# -*- coding: utf-8 -*-
r"""3.8 独立检索评测：30 题 × 11 配置，hit@1/3/5 + 组覆盖率 + MRR + 平均耗时。

口径（跑之前写死，跑完不改）：
- 题库：直接复用 _bench_mode.CASES 的 30 题（20 单跳 + 10 多跳，顺序不变，不改 _bench_mode.py）
- gold：不再用 chunk_id（换切分策略后 id 对不上），改成「文本关键词组」GOLD_KW[i]：
  每组是若干必须同时出现在同一个 chunk 里的子串（忽略大小写）；单跳题 1 组，多跳题 2 组。
  关键词取自线上 kb_chunks_v2 里 1:1:N 原文（已逐题核对）。
- hit@k（严格）：top-k 里覆盖了全部关键词组 → 1，否则 0（多跳题要两组都进 top-k 才算）
- cov@k：top-k 覆盖的组数 / 总组数（看「只答对一半」的情况）
- MRR@5：第一个命中任意一组的 chunk 的排名倒数
- top_k = 5，30 题单轮（检索无随机性）
- 索引建在系统临时目录的独立 PersistentClient 里，不碰线上 chroma_db
- 索引文档：http-02-cors.md（doc_id=cors, md）+ 干扰文档 python-01-asyncio-task.md（doc_id=python, md）
  和 a111.txt（doc_id=a111, txt）—— 过滤类配置靠它们体现差别
- embedding：RealEmbedder（bge-large-zh-v1.5，1024 维，真实接口）

用法（在 services/kb-qa 下）：
    ..\..\.venv\Scripts\python.exe scripts\eval_retrieval.py
    ..\..\.venv\Scripts\python.exe scripts\eval_retrieval.py --out D:\practice\ch3
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.config import get_env  # noqa: E402  （import 即 load_dotenv）
import chromadb  # noqa: E402
from app.core.vector_store import VectorStore  # noqa: E402
from app.services.embedder import RealEmbedder  # noqa: E402
from app.services.parser import parse_file  # noqa: E402
from app.services.retriever import retrieve  # noqa: E402
from app.services.splitter import split, split_markdown, split_parent_child  # noqa: E402
from _bench_mode import CASES  # noqa: E402

TOP_K = 5
TENANT = "eval"
FILES = ROOT / "data" / "files"
SWITCHES = ["QUERY_REWRITE", "QUERY_REWRITE_ALL", "HYDE",
            "QUERY_DECOMPOSE", "QUERY_DECOMPOSE_ALL", "HYBRID", "RERANK"]

# 与 _bench_mode.CASES 一一对应（30 条）。每组 = 必须出现在同一个 chunk 里的子串列表。
GOLD_KW = [
    # 1-8 单跳
    [["跨源资源共享"]],                                                        # 跨源资源共享是什么
    [["视为简单请求", "HEAD"]],                                                # 简单请求的方法
    [["OPTIONS 方法发起", "预检请求"]],                                        # 预检用哪个方法
    [["Access-Control-Max-Age", "单位为秒"]],                                  # Max-Age 单位
    [["身份凭证", "通配符"]],                                                  # 凭证请求能否用 *
    [["text/plain", "multipart/form-data", "application/x-www-form-urlencoded"]],  # 三种 Content-Type
    [["JavaScript 代码层面无法获知", "控制台"]],                                # 失败原因能否知道
    [["@font-face", "WebGL"]],                                                 # 哪些场景需要 CORS
    # 9-12 多跳
    [["跨源资源共享"], ["跨站请求伪造"]],                                      # CORS vs CSRF
    [["不会触发 CORS 预检请求"], ["需预检的请求"]],                            # 简单请求 vs 预检请求
    [["Access-Control-Request-Method", "Access-Control-Request-Headers"],
     ["Access-Control-Allow-Methods", "Access-Control-Allow-Origin"]],         # 预检请求头/响应头
    [["Access-Control-Allow-Methods", "允许客户端使用"],
     ["Access-Control-Allow-Headers", "允许请求中携带"]],                       # Allow-Methods / Headers 作用
    # 13-24 单跳
    [["OPTIONS", "用于从服务器获取更多信息"]],                                 # OPTIONS 作用
    [["任意外源"]],                                                            # ACAO: * 表示什么
    [["Access-Control-Allow-Origin: https://foo.example"]],                    # 只允许 foo.example
    [["204 No Content"]],                                                      # 预检响应状态码
    [["Access-Control-Max-Age", "默认值是 5 秒"]],                             # Max-Age 默认值
    [["@font-face", "WebGL"]],                                                 # 哪些 Web 资源类型
    [["同源策略"]],                                                            # XHR/Fetch 遵循什么策略
    [["控制台"]],                                                              # 失败后去哪里看错误
    [["跨站请求伪造"]],                                                        # 简单请求动机与 CSRF
    [["实际的 POST 请求不会携带"]],                                            # 实际请求带 A-C-Request-* 吗
    [["预检请求与重定向"]],                                                    # 预检重定向
    [["X-PINGOTHER", "非标准"]],                                               # 示例里哪个自定义标头
    # 25-30 多跳
    [["Access-Control-Request-Method"], ["X-PINGOTHER: pingpong"]],            # 两类头区别
    [["任意外源"], ["附带身份凭证", "通配符"]],                                 # ACAO 何时 * 何时明确值
    [["使用下列方法之一", "HEAD"],
     ["text/plain", "multipart/form-data", "application/x-www-form-urlencoded"]],  # 简单请求方法+Content-Type 限制
    [["同源策略"], ["CORS 机制允许"]],                                          # 同源策略限制 & CORS 如何放宽
    [["首先发起", "预检请求"], ["Access-Control-Max-Age", "缓存"]],             # 谁先发 & 如何减少预检
    [["同时携带了", "OPTIONS 预检请求"],
     ["告知服务器", "Access-Control-Request-"]],                                # 两个 A-C-Request-* 各告知什么
]

DOCS = [
    {"doc_id": "cors", "file": "http-02-cors.md", "doc_type": "md"},
    {"doc_id": "python", "file": "python-01-asyncio-task.md", "doc_type": "md"},
    {"doc_id": "a111", "file": "7466463203ee4b2e871453f09ba39b43_a111.txt", "doc_type": "txt"},
]

CONFIGS = [
    {"name": "基线 fixed 200/50", "index": "fixed", "env": {}},
    {"name": "markdown 切分", "index": "markdown", "env": {}},
    {"name": "markdown+父子块", "index": "parent_child", "env": {}},
    {"name": "+改写 QUERY_REWRITE=1", "index": "fixed", "env": {"QUERY_REWRITE": "1"}},
    {"name": "+改写(全量 ALL)", "index": "fixed",
     "env": {"QUERY_REWRITE": "1", "QUERY_REWRITE_ALL": "1"}},
    {"name": "+HyDE HYDE=1", "index": "fixed", "env": {"HYDE": "1"}},
    {"name": "+拆解 QUERY_DECOMPOSE=1", "index": "fixed", "env": {"QUERY_DECOMPOSE": "1"}},
    {"name": "+rerank RERANK=1", "index": "fixed", "env": {"RERANK": "1"}},
    {"name": "+hybrid HYBRID=1", "index": "fixed", "env": {"HYBRID": "1"}},
    {"name": "+doc_id过滤(cors)", "index": "fixed", "env": {}, "filters": {"doc_id": "cors"}},
    {"name": "+doc_type过滤(md)", "index": "fixed", "env": {}, "filters": {"doc_type": "md"}},
]


def _log_path() -> Path:
    raw = get_env("LLM_CALL_LOG")
    return Path(raw) if raw else ROOT.parents[1] / "logs" / "llm_calls.jsonl"


def _llm_counts() -> dict:
    """读 llm_calls.jsonl，按 feature 统计成功调用次数（没有文件 → 空 dict）。"""
    path = _log_path()
    if not path.exists():
        return {}
    counts: dict = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if rec.get("ok"):
            f = rec.get("feature") or "?"
            counts[f] = counts.get(f, 0) + 1
    return counts


def _set_env(env: dict) -> None:
    for k in SWITCHES:
        os.environ[k] = "0"
    os.environ.update(env)


def _build_index(client, name: str, strategy: str, embedder) -> VectorStore:
    store = VectorStore(client=client, collection_name=name)
    for d in DOCS:
        text = parse_file(FILES / d["file"])
        metas = None
        if strategy == "fixed":
            chunks = split(text, 200, 50)
        elif strategy == "markdown":
            chunks = split_markdown(text, 200, 50)
        elif strategy == "parent_child":
            pairs = split_parent_child(text, 800, 200, 50)
            chunks = [p["child"] for p in pairs]
            metas = [{"parent_text": p["parent"]} for p in pairs]
        else:
            raise ValueError(f"未知 strategy: {strategy}")
        vectors = embedder.embed_batch(chunks, batch_size=32)
        store.add(TENANT, d["doc_id"], chunks, vectors, metas=metas,
                  extra_meta={"doc_type": d["doc_type"]})
    return store


def _group_hit(group: list[str], texts: list[str]) -> bool:
    kws = [k.lower() for k in group]
    return any(all(k in t for k in kws) for t in texts)


def _score(hits: list[dict], groups: list[list[str]]) -> dict:
    texts = [(h.get("text") or "").lower() for h in hits]
    out: dict = {}
    for k in (1, 3, 5):
        top = texts[:k]
        cov = sum(1 for g in groups if _group_hit(g, top)) / len(groups)
        out[f"hit@{k}"] = 1 if cov >= 1 - 1e-9 else 0
        out[f"cov@{k}"] = round(cov, 3)
    rr = 0.0
    for rank, t in enumerate(texts[:5], start=1):
        if any(_group_hit(g, [t]) for g in groups):
            rr = 1.0 / rank
            break
    out["rr"] = round(rr, 3)
    return out


def _coverage_check(store: VectorStore) -> tuple[int, list[int]]:
    """索引里「能检出」的题数：全部关键词组都能在索引某 chunk 里找到。"""
    texts = [c["text"].lower() for c in store.get_all(TENANT)]
    ok, bad = 0, []
    for i, groups in enumerate(GOLD_KW, start=1):
        if all(_group_hit(g, texts) for g in groups):
            ok += 1
        else:
            bad.append(i)
    return ok, bad


def _run_config(cfg: dict, store: VectorStore, embedder) -> dict:
    _set_env(cfg.get("env") or {})
    filters = cfg.get("filters")
    before = _llm_counts()
    rows = []
    t_all = time.perf_counter()
    for i, (case, groups) in enumerate(zip(CASES, GOLD_KW), start=1):
        t0 = time.perf_counter()
        hits = retrieve(case["q"], TENANT, embedder, store, top_k=TOP_K, filters=filters)
        ms = (time.perf_counter() - t0) * 1000
        s = _score(hits, groups)
        rows.append({
            "i": i, "q": case["q"], "type": case["type"],
            "hit@1": s["hit@1"], "hit@3": s["hit@3"], "hit@5": s["hit@5"],
            "cov@3": s["cov@3"], "cov@5": s["cov@5"], "rr": s["rr"],
            "ms": round(ms, 1),
            "top": [h.get("chunk_id") for h in hits],
        })
    wall = time.perf_counter() - t_all
    after = _llm_counts()
    llm_used = {f: after.get(f, 0) - before.get(f, 0)
                for f in ("rewrite", "hyde", "decompose") if after.get(f, 0) - before.get(f, 0) > 0}
    n = len(rows)
    return {
        "name": cfg["name"], "index": cfg["index"], "env": cfg.get("env") or {},
        "filters": filters,
        "hit@1": round(sum(r["hit@1"] for r in rows) / n * 100, 1),
        "hit@3": round(sum(r["hit@3"] for r in rows) / n * 100, 1),
        "hit@5": round(sum(r["hit@5"] for r in rows) / n * 100, 1),
        "cov@3": round(sum(r["cov@3"] for r in rows) / n * 100, 1),
        "mrr@5": round(sum(r["rr"] for r in rows) / n, 4),
        "avg_ms": round(sum(r["ms"] for r in rows) / n, 1),
        "wall_s": round(wall, 1),
        "llm_calls": llm_used,
        "missed": [r["i"] for r in rows if not r["hit@3"]],
        "rows": rows,
    }


def _fmt_table(results: list[dict]) -> str:
    head = f"{'配置':<26}{'hit@1':>7}{'hit@3':>7}{'hit@5':>7}{'cov@3':>7}{'MRR@5':>8}{'平均ms':>9}{'总耗时s':>9}  LLM调用"
    lines = [head, "-" * len(head)]
    for r in results:
        if "error" in r:
            lines.append(f"{r['name']:<26}  失败：{r['error']}")
            continue
        calls = ",".join(f"{k}×{v}" for k, v in r["llm_calls"].items()) or "-"
        lines.append(
            f"{r['name']:<26}{r['hit@1']:>7.1f}{r['hit@3']:>7.1f}{r['hit@5']:>7.1f}"
            f"{r['cov@3']:>7.1f}{r['mrr@5']:>8.4f}{r['avg_ms']:>9.1f}{r['wall_s']:>9.1f}  {calls}"
        )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=r"D:\practice\ch3", help="输出目录")
    ap.add_argument("--top-k", type=int, default=TOP_K)
    args = ap.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    assert len(CASES) == len(GOLD_KW) == 30, (len(CASES), len(GOLD_KW))
    embedder = RealEmbedder()

    saved_env = {k: os.environ.get(k) for k in SWITCHES}
    tmp = tempfile.mkdtemp(prefix="rag_eval_")
    lines: list[str] = []
    try:
        client = chromadb.PersistentClient(path=tmp)
        stores: dict = {}
        index_info = []
        for strat in ("fixed", "markdown", "parent_child"):
            t0 = time.perf_counter()
            stores[strat] = _build_index(client, f"eval_{strat}", strat, embedder)
            ok, bad = _coverage_check(stores[strat])
            n_chunks = len(stores[strat].get_all(TENANT))
            index_info.append((strat, n_chunks, ok, bad, round(time.perf_counter() - t0, 1)))

        lines.append("3.8 独立检索评测（30 题，top_k=%d，bge-large-zh-v1.5 真实 embedding）" % args.top_k)
        lines.append("运行时间：" + datetime.now().astimezone().isoformat(timespec="seconds"))
        lines.append("索引文档：" + "，".join(f"{d['doc_id']}({d['doc_type']})={d['file']}" for d in DOCS))
        lines.append("")
        lines.append("索引概况（策略 / chunk 数 / 关键词可检出题数 / 不可检出题号 / 建索引耗时s）：")
        for strat, n_chunks, ok, bad, sec in index_info:
            lines.append(f"  {strat:<14} chunks={n_chunks:<4} 可检出={ok}/30 不可检出题={bad or '-'} 建索引={sec}s")
        lines.append("")

        results = []
        for cfg in CONFIGS:
            try:
                r = _run_config(cfg, stores[cfg["index"]], embedder)
            except Exception as e:  # noqa: BLE001
                r = {"name": cfg["name"], "error": f"{type(e).__name__}: {e}"}
            results.append(r)
            print(f"[done] {cfg['name']}: " +
                  ("失败 " + r["error"] if "error" in r else
                   f"hit@1={r['hit@1']} hit@3={r['hit@3']} hit@5={r['hit@5']} mrr={r['mrr@5']} avg={r['avg_ms']}ms"))

        lines.append("消融表（hit/cov 为百分比；MRR@5 满分 1；平均ms 含改写/HyDE/拆解/rerank 的网络调用）：")
        lines.append(_fmt_table(results))
        lines.append("")
        lines.append("未进 top-5 的题号（hit@5=0）：")
        for r in results:
            if "error" in r:
                continue
            m5 = [row["i"] for row in r["rows"] if not row["hit@5"]]
            lines.append(f"  {r['name']:<26} {m5 or '-'}")
        lines.append("")
        lines.append("逐配置未进 top-3 明细（题号+问题）：")
        for r in results:
            if "error" in r:
                continue
            if not r["missed"]:
                lines.append(f"  {r['name']}: 无（30/30 进 top-3）")
                continue
            lines.append(f"  {r['name']}:")
            for row in r["rows"]:
                if not row["hit@3"]:
                    lines.append(f"    - [{row['i']}] {row['q']}  (cov@3={row['cov@3']}, top={row['top']})")

        txt = "\n".join(lines) + "\n"
        (out_dir / "eval_retrieval.txt").write_text(txt, encoding="utf-8")
        payload = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "top_k": args.top_k,
            "docs": DOCS,
            "index_info": [{"strategy": s, "chunks": n, "detectable": ok, "undetectable_q": bad}
                           for s, n, ok, bad, _ in index_info],
            "configs": results,
        }
        (out_dir / "eval_retrieval.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(txt)
        return 0
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
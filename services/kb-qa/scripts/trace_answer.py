# -*- coding: utf-8 -*-
"""3.9 故障归因脚本：一个问题 → 三步定位「检索 / 上下文组装 / 模型理解」哪一步掉了。

用法（在 services/kb-qa 下）：
    ..\\..\\.venv\\Scripts\\python.exe scripts\\trace_answer.py "CORS 和 CSRF 有什么区别？" --kw 跨源资源共享 --kw 跨站请求伪造

参数：
    question          要归因的问题
    --kw  KW          应答片段里必须出现的词（可多次传；传多个 = 多跳题每个都要出现）
    --tenant 1        租户 id（默认 1 = alice）
    --top-k 3         传入 generate 的命中数（默认 3，与线上 rag_answer 默认一致）

输出：
  ① 不走 rerank / 不走任何增强的原始向量检索 top-k
  ② 按当前 env 开关（REWRITE/HYDE/DECOMPOSE/HYBRID/RERANK）走完整检索的 top-k
  ③ build_context 组装出来的 context 是否包含应答关键词
  ④ generate 的 answer / citations / bad_citations
  ⑤ 结论行：归因：检索问题 / 上下文组装问题 / 模型理解问题 / 正常

三步归因规则：
  - ① 正确内容没进 top-k（且在 ② 完整管线里也没有） → 检索问题
  - ② 有命中但 build_context 后的 context 里没有（例如父块没带、被截断） → 上下文组装问题
  - ③ context 里有但回答「资料中未提及」/ 引用为空或越界 → 模型理解问题
  - 全部通过 → 正常
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_env  # noqa: E402,F401
from app.core.vector_store import VectorStore  # noqa: E402
from app.services.embedder import RealEmbedder  # noqa: E402
from app.services.generator import build_context, generate  # noqa: E402
from app.services.retriever import retrieve  # noqa: E402

SWITCHES = ["QUERY_REWRITE", "QUERY_REWRITE_ALL", "HYDE",
            "QUERY_DECOMPOSE", "QUERY_DECOMPOSE_ALL", "HYBRID", "RERANK"]


def _raw_retrieve(question, tenant, embedder, store, top_k):
    """关掉所有增强开关，只看向量 top-k 原始排序。"""
    saved = {k: os.environ.get(k) for k in SWITCHES}
    try:
        for k in SWITCHES:
            os.environ[k] = "0"
        return retrieve(question, tenant, embedder, store, top_k=top_k)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _kw_in(kw: str, text: str) -> bool:
    return kw.lower() in text.lower()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--kw", action="append", default=[])
    ap.add_argument("--tenant", default="1")
    ap.add_argument("--top-k", type=int, default=3)
    args = ap.parse_args()
    q, kws = args.question, args.kw

    store = VectorStore(collection_name="kb_chunks_v2")
    embedder = RealEmbedder()

    on = [k for k in SWITCHES if os.environ.get(k) == "1"]
    print(f"问题：{q}")
    print(f"租户：{args.tenant}  top_k={args.top_k}  当前开启的开关：{on or '无'}")
    print()

    raw = _raw_retrieve(q, args.tenant, embedder, store, args.top_k)
    print(f"① 原始向量检索 top-{args.top_k}（无改写/HyDE/拆解/hybrid/rerank）：")
    for i, h in enumerate(raw, 1):
        m = h.get("meta") or {}
        print(f"  [{i}] {h.get('chunk_id')}  score={h.get('score'):.4f}  "
              f"{h.get('text', '')[:60]!r}")
    print()

    hits = retrieve(q, args.tenant, embedder, store, top_k=args.top_k)
    print(f"② 完整管线检索 top-{args.top_k}（按当前 env 开关）：")
    for i, h in enumerate(hits, 1):
        extra = f"  rerank_score={h['rerank_score']:.4f}" if "rerank_score" in h else ""
        print(f"  [{i}] {h.get('chunk_id')}  score={h.get('score'):.4f}{extra}  "
              f"{h.get('text', '')[:60]!r}")
    print()

    context = build_context(hits)
    print("③ 组装后的 context（build_context）：")
    for line in context.splitlines():
        print("  | " + line)
    kw_state: dict = {}
    if kws:
        print("   应答关键词在 context 中：")
        for kw in kws:
            hit = _kw_in(kw, context)
            kw_state[kw] = hit
            print(f"     - {kw!r}: {'命中' if hit else '缺失'}")
    print()

    ans = generate(q, hits)
    print("④ generate：")
    print(f"  answer: {ans['answer']}")
    print(f"  citations: {ans['citations']}  bad_citations: {ans['bad_citations']}")
    print()

    # ---------- 归因 ----------
    if kws and not all(kw_state.values()):
        missing = [k for k, v in kw_state.items() if not v]
        verdict = f"归因：检索问题（top-k / context 里缺关键词 {missing}）"
    elif not hits:
        verdict = "归因：检索问题（top-0 空结果）"
    elif "资料中未提及" in ans["answer"] or not ans["citations"] or ans["bad_citations"]:
        verdict = "归因：模型理解问题（context 里有内容，但回答拒答 / 引用为空 / 引用越界）"
    else:
        verdict = "归因：正常（检索命中 → context 带上 → 模型给出带引用的回答）"
    print(verdict)
    return 0


if __name__ == "__main__":
    sys.exit(main())
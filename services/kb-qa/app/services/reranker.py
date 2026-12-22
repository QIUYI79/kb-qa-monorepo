"""reranker: 召回后精排。硅基流动 /rerank 接口，bge-reranker-v2-m3。

RERANK=1 开启。任何失败回退原顺序，绝不阻断检索。
"""
import os

import httpx

from app.config import get_api_key, get_env


def enabled() -> bool:
    return os.environ.get("RERANK", "0") == "1"


def rerank(question: str, hits: list[dict], top_k: int = 3) -> list[dict]:
    if not enabled() or len(hits) <= 1:
        return hits[:top_k]
    try:
        base = get_env("EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1").rstrip("/")
        model = get_env("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
        resp = httpx.post(
            f"{base}/rerank",
            headers={"Authorization": f"Bearer {get_api_key()}"},
            json={
                "model": model,
                "query": question,
                "documents": [h["text"] for h in hits],
                "top_n": top_k,
                "return_documents": False,
            },
            timeout=15.0,
        )
        if resp.status_code != 200:
            return hits[:top_k]
        results = resp.json()["results"]
        ranked = []
        for r in sorted(results, key=lambda x: x["relevance_score"], reverse=True):
            hit = dict(hits[r["index"]])
            hit["rerank_score"] = r["relevance_score"]
            ranked.append(hit)
        return ranked[:top_k] or hits[:top_k]
    except Exception:
        return hits[:top_k]

"""Versioned RAG API: retrieval and single-shot RAG answer.

Tenant identity is derived from JWT; public request bodies never accept
tenant_id. Business Agents call these endpoints through KbqaClient.
"""
import asyncio
from collections.abc import AsyncIterator
from functools import lru_cache
import json
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.redact import redact_secrets
from app.core.trace import get_trace_id
from app.core.vector_store import VectorStore
from app.deps import get_current_tenant
from app.services.embedder import RealEmbedder
from app.services.generator import (
    check_citations,
    extract_citations,
    generate,
    stream_generate_async,
)
from app.services.retriever import retrieve

router = APIRouter(prefix="/api/v1", tags=["rag-v1"])


@lru_cache(maxsize=1)
def _get_store() -> VectorStore:
    return VectorStore(collection_name="kb_chunks_v2")


@lru_cache(maxsize=1)
def _get_embedder() -> RealEmbedder:
    return RealEmbedder()


class RetrieveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=3, ge=1, le=10)
    # 3.7 元数据过滤：可选等值条件；tenant 永远来自 JWT，不从 body 取
    doc_type: str | None = Field(default=None, max_length=16)
    doc_id: str | None = Field(default=None, max_length=32)


def _filters_of(body) -> dict | None:
    f = {k: v for k, v in {"doc_type": body.doc_type, "doc_id": body.doc_id}.items() if v}
    return f or None


class HitOut(BaseModel):
    chunk_id: str
    text: str
    score: float = Field(description="L2 distance, smaller is closer")
    meta: dict


class RetrieveOut(BaseModel):
    hits: list[HitOut]


class RagAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=3, ge=1, le=10)
    doc_type: str | None = Field(default=None, max_length=16)
    doc_id: str | None = Field(default=None, max_length=32)


class SourceOut(BaseModel):
    chunk_id: str
    score: float


class RagAnswerOut(BaseModel):
    answer: str
    citations: list[int]
    bad_citations: list[int]
    sources: list[SourceOut]


def _hit_out(hit: dict) -> HitOut:
    return HitOut(
        chunk_id=hit["chunk_id"],
        text=hit["text"],
        score=float(hit["score"]),
        meta=hit.get("meta") or {},
    )


@router.post("/retrieve", response_model=RetrieveOut)
def retrieve_api(body: RetrieveIn, tenant: str = Depends(get_current_tenant)):
    hits = retrieve(
        body.question, tenant, _get_embedder(), _get_store(), top_k=body.top_k,
        filters=_filters_of(body),
    )
    return RetrieveOut(hits=[_hit_out(hit) for hit in hits])


@router.post("/rag/answer", response_model=RagAnswerOut)
def rag_answer_api(body: RagAnswerIn, tenant: str = Depends(get_current_tenant)):
    hits = retrieve(
        body.question, tenant, _get_embedder(), _get_store(), top_k=body.top_k,
        filters=_filters_of(body),
    )
    if not hits:
        raise HTTPException(status_code=404, detail="未找到相关内容")

    result = generate(body.question, hits)
    return RagAnswerOut(
        answer=result["answer"],
        citations=result["citations"],
        bad_citations=result["bad_citations"],
        sources=[SourceOut(chunk_id=hit["chunk_id"], score=float(hit["score"]))
                 for hit in hits],
    )


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/rag/stream")
async def rag_stream_api(body: RagAnswerIn,
                         tenant: str = Depends(get_current_tenant)):
    """真实 API 层 SSE：检索后逐 token 推送，最后给完整答案与引用。

    事件顺序：start → token* → done；异常时发 error（脱敏后）并结束。
    """
    request_t0 = time.perf_counter()
    hits = await asyncio.to_thread(
        retrieve, body.question, tenant, _get_embedder(), _get_store(),
        top_k=body.top_k, filters=_filters_of(body),
    )
    if not hits:
        raise HTTPException(status_code=404, detail="未找到相关内容")

    sources = [SourceOut(chunk_id=hit["chunk_id"], score=float(hit["score"]))
               for hit in hits]
    trace_id = get_trace_id()

    async def event_stream() -> AsyncIterator[str]:
        yield _sse("start", {
            "type": "start",
            "n_hits": len(hits),
            "sources": [s.model_dump() for s in sources],
            "trace_id": trace_id,
        })
        pieces: list[str] = []
        first_token_ms: float | None = None
        try:
            async for piece in stream_generate_async(body.question, hits):
                if not piece:
                    continue
                if first_token_ms is None:
                    first_token_ms = round(
                        (time.perf_counter() - request_t0) * 1000, 1)
                pieces.append(piece)
                yield _sse("token", {"type": "token", "text": piece})
        except Exception as exc:
            safe = redact_secrets(str(exc))[:300]
            yield _sse("error", {"type": "error", "message": safe})
            return

        answer = "".join(pieces)
        n = len(hits)
        yield _sse("done", {
            "type": "done",
            "answer": answer,
            "citations": extract_citations(answer, n),
            "bad_citations": check_citations(answer, n),
            "sources": [s.model_dump() for s in sources],
            "first_token_ms": first_token_ms,
        })

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
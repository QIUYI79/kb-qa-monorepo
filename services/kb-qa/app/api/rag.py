"""Versioned RAG API: retrieval and single-shot RAG answer.

Tenant identity is derived from JWT; public request bodies never accept
tenant_id. Business Agents call these endpoints through KbqaClient.
"""
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.vector_store import VectorStore
from app.deps import get_current_tenant
from app.services.embedder import RealEmbedder
from app.services.generator import generate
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
        body.question, tenant, _get_embedder(), _get_store(), top_k=body.top_k
    )
    return RetrieveOut(hits=[_hit_out(hit) for hit in hits])


@router.post("/rag/answer", response_model=RagAnswerOut)
def rag_answer_api(body: RagAnswerIn, tenant: str = Depends(get_current_tenant)):
    hits = retrieve(
        body.question, tenant, _get_embedder(), _get_store(), top_k=body.top_k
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
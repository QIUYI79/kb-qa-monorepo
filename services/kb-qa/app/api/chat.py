"""api/chat: 问答。租户只从 deps 注入，接口签名里没有 tenant_id。

mode=auto 是向后兼容的关键：老调用方不传也能跑。
  fast  —— 单次 retrieve → generate（1 次 LLM）
  agent —— Agent 循环 decide → retrieve → decide(finish)（2+ 次 LLM）
  auto  —— is_simple(question) 为真走 fast，否则走 agent
"""
import asyncio
import logging
from contextlib import AsyncExitStack
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent.llm import make_decide
from app.agent.mcp_client import mcp_retrieve_tool
from app.agent.router import is_simple
from app.agent.runtime import AgentRuntime, AgentState, ToolRegistry
from app.agent.tools import make_calc_tool, make_refuse_tool, make_retrieve_tool
from app.agent.verifier import verify
from app.config import get_env
from app.core.vector_store import VectorStore
from app.deps import get_current_tenant
from app.services.embedder import RealEmbedder
from app.services.generator import (check_citations, extract_citations, generate)
from app.services.retriever import retrieve

log = logging.getLogger(__name__)

MAX_VERIFIER_RETRY = 1
SAFE_REFUSAL = "抱歉，本次问答未能获得可验证的依据。"

router = APIRouter(prefix="/api/chat", tags=["chat"],
                   dependencies=[Depends(get_current_tenant)])


@lru_cache(maxsize=1)
def _get_store() -> VectorStore:
    """延迟构造：模块 import 时不连库、不读 key，避免 import 阶段就崩。"""
    return VectorStore(collection_name="kb_chunks_v2")


@lru_cache(maxsize=1)
def _get_embedder() -> RealEmbedder:
    return RealEmbedder()


@lru_cache(maxsize=1)
def _get_decide():
    """decide 无状态，复用同一个 ChatClient（保持连接池，别每个请求新建）。"""
    return make_decide()


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=3, ge=1, le=10)
    mode: Literal["auto", "fast", "agent"] = "auto"


class SourceOut(BaseModel):
    chunk_id: str
    score: float = Field(description="L2 距离，越小越相近")


class ChatOut(BaseModel):
    answer: str
    citations: list[int] = Field(
        description="答案实际用到的合法编号（升序去重），评测脚本读这个字段")
    bad_citations: list[int] = Field(
        description="越界引用编号，空列表表示全部合法；仅用于调试")
    sources: list[SourceOut]


def _fast(body: ChatIn, tenant: str) -> ChatOut:
    hits = retrieve(body.question, tenant, _get_embedder(), _get_store(),
                    top_k=body.top_k)
    if not hits:
        raise HTTPException(status_code=404, detail="未找到相关内容")

    result = generate(body.question, hits)

    return ChatOut(
        answer=result["answer"],
        citations=result["citations"],
        bad_citations=result["bad_citations"],
        sources=[SourceOut(chunk_id=h["chunk_id"], score=float(h["score"]))
                 for h in hits],
    )


def _mcp_enabled() -> bool:
    return get_env("MCP_ENABLED", "1") == "1"


async def _agent_once_async(body: ChatIn, tenant: str,
                            collected: list[dict]) -> AgentState:
    registry = ToolRegistry()
    async with AsyncExitStack() as stack:
        if _mcp_enabled():
            retrieve_tool = await stack.enter_async_context(
                mcp_retrieve_tool(tenant, body.top_k, collected)
            )
        else:
            retrieve_tool = make_retrieve_tool(
                _get_store(), _get_embedder(), tenant,
                top_k=body.top_k, collected=collected,
            )
        registry.register(retrieve_tool)
        registry.register(make_calc_tool())
        registry.register(make_refuse_tool())

        runtime = AgentRuntime(_get_decide(), registry)
        return await runtime.run(
            AgentState(goal=body.question, tenant_id=tenant)
        )


def _agent_once(body: ChatIn, tenant: str,
                collected: list[dict]) -> AgentState:
    # FastAPI sync routes run in a worker thread, so asyncio.run is legal here.
    return asyncio.run(_agent_once_async(body, tenant, collected))


def _agent(body: ChatIn, tenant: str) -> ChatOut:
    retry_body = body
    state: AgentState | None = None
    collected: list[dict] = []
    verdict = None

    for attempt in range(MAX_VERIFIER_RETRY + 1):
        collected = []
        state = _agent_once(retry_body, tenant, collected)
        citations = extract_citations(state.answer, len(collected))
        bad_citations = check_citations(state.answer, len(collected))
        verdict = verify(
            state.answer, citations, bad_citations,
            n_chunks=len(collected), hits=len(collected),
        )
        log.info("agent verifier attempt=%s action=%s reason=%s",
                 attempt + 1, verdict.action, verdict.reason)

        if verdict.action != "retry" or attempt == MAX_VERIFIER_RETRY:
            break

        feedback = (
            f"\n\n上一轮答案未通过校验：{verdict.reason}。"
            "请重新检索并修正：每个实质结论都必须使用本次检索返回的 [n] 引用，"
            "不得使用不存在的编号。"
        )
        retry_body = body.model_copy(
            update={"question": body.question + feedback}
        )

    assert state is not None and verdict is not None
    if verdict.action != "accept":
        return ChatOut(
            answer=SAFE_REFUSAL,
            citations=[],
            bad_citations=[],
            sources=[SourceOut(chunk_id=c["chunk_id"], score=float(c["score"]))
                     for c in collected],
        )

    return ChatOut(
        answer=state.answer,
        citations=extract_citations(state.answer, len(collected)),
        bad_citations=check_citations(state.answer, len(collected)),
        sources=[SourceOut(chunk_id=c["chunk_id"], score=float(c["score"]))
                 for c in collected],
    )


@router.post("", response_model=ChatOut)
def chat(body: ChatIn, tenant: str = Depends(get_current_tenant)):
    if body.mode == "agent" or (body.mode == "auto" and not is_simple(body.question)):
        return _agent(body, tenant)
    return _fast(body, tenant)
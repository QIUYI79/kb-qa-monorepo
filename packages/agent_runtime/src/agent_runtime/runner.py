"""High-level RAG Agent runner.

Business Agents should normally call this instead of rebuilding the tool
registry and verifier loop. All knowledge access still crosses KbqaClient.
"""
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from .citations import check_citations, extract_citations
from .kbqa_client import KbqaClient
from .llm import make_decide
from .runtime import AgentRuntime, AgentState, ToolRegistry
from .tools import make_calc_tool, make_refuse_tool, make_retrieve_tool
from .verifier import verify

log = logging.getLogger(__name__)

MAX_VERIFIER_RETRY = 1
SAFE_REFUSAL = "抱歉，本次问答未能获得可验证的依据。"


@dataclass
class AgentResult:
    answer: str
    citations: list[int]
    bad_citations: list[int]
    sources: list[dict]
    trace: list[dict] = field(default_factory=list)
    attempts: int = 0
    refused: bool = False


async def run_rag_agent(
    question: str,
    token: str,
    *,
    base_url: str | None = None,
    top_k: int = 3,
    max_steps: int = 6,
    max_verifier_retry: int = MAX_VERIFIER_RETRY,
    context: dict | None = None,
    decide_fn: Callable[..., Awaitable[dict]] | None = None,
) -> AgentResult:
    async with KbqaClient(base_url=base_url, token=token) as client:
        current_question = question
        decide = decide_fn or make_decide()

        for attempt in range(max_verifier_retry + 1):
            collected: list[dict] = []
            registry = ToolRegistry()
            registry.register(make_retrieve_tool(client, top_k=top_k,
                                                 collected=collected))
            registry.register(make_calc_tool())
            registry.register(make_refuse_tool())

            state = await AgentRuntime(decide, registry).run(
                AgentState(
                    goal=current_question,
                    context=context or {},
                    max_steps=max_steps,
                )
            )
            citations = extract_citations(state.answer, len(collected))
            bad_citations = check_citations(state.answer, len(collected))
            verdict = verify(
                state.answer,
                citations,
                bad_citations,
                n_chunks=len(collected),
                hits=len(collected),
            )
            log.info(
                "agent verifier attempt=%s action=%s reason=%s",
                attempt + 1,
                verdict.action,
                verdict.reason,
            )

            if verdict.action == "accept":
                return AgentResult(
                    answer=state.answer,
                    citations=citations,
                    bad_citations=bad_citations,
                    sources=collected,
                    trace=state.trace,
                    attempts=attempt + 1,
                )

            if verdict.action != "retry" or attempt == max_verifier_retry:
                return AgentResult(
                    answer=SAFE_REFUSAL,
                    citations=[],
                    bad_citations=[],
                    sources=collected,
                    trace=state.trace,
                    attempts=attempt + 1,
                    refused=True,
                )

            current_question = (
                question
                + f"\n\n上一轮答案未通过校验：{verdict.reason}。"
                "请重新检索并修正：每个实质结论都必须使用本次检索返回的 [n] 引用，"
                "不得使用不存在的编号。"
            )

    raise AssertionError("unreachable")
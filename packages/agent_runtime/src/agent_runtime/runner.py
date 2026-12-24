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
from .memory import LongTermMemory, SessionMemory
from .router import route_question
from .runtime import AgentRuntime, AgentState, Tool, ToolRegistry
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
    route: str = "agent"


async def _run_fast_path(client: KbqaClient, question: str,
                         top_k: int, *, strict_rag: bool = True,
                         require_citations: bool = True) -> AgentResult | None:
    """Try the single-shot RAG endpoint. Return None to fall back to the loop."""
    try:
        payload = await client.rag_answer(question, top_k=top_k)
    except RuntimeError as exc:
        if " 404:" in str(exc):
            return AgentResult(
                answer=SAFE_REFUSAL,
                citations=[],
                bad_citations=[],
                sources=[],
                trace=[{"type": "fast_path", "status": "no_hits"}],
                attempts=1,
                refused=True,
                route="fast",
            )
        log.warning("fast path 请求失败，回退 Agent 循环: %s", exc)
        return None

    answer = str(payload.get("answer") or "")
    sources = list(payload.get("sources") or [])
    citations = extract_citations(answer, len(sources))
    bad_citations = check_citations(answer, len(sources))
    verdict = verify(
        answer,
        citations,
        bad_citations,
        n_chunks=len(sources),
        hits=len(sources),
        strict_rag=strict_rag,
        require_citations=require_citations,
    )
    if verdict.action != "accept":
        log.info(
            "fast path verifier action=%s reason=%s，回退 Agent 循环",
            verdict.action, verdict.reason,
        )
        return None
    return AgentResult(
        answer=answer,
        citations=citations,
        bad_citations=bad_citations,
        sources=sources,
        trace=[{"type": "fast_path", "status": "accepted"}],
        attempts=1,
        route="fast",
    )


async def run_rag_agent(
    question: str,
    token: str,
    *,
    base_url: str | None = None,
    top_k: int = 3,
    max_steps: int = 6,
    max_verifier_retry: int = MAX_VERIFIER_RETRY,
    context: dict | None = None,
    history: list[dict[str, str]] | None = None,
    enable_fast_path: bool = True,
    strict_rag: bool = True,
    require_citations: bool = True,
    extra_tools: list[Tool] | None = None,
    decide_fn: Callable[..., Awaitable[dict]] | None = None,
    session_id: str | None = None,
    session_memory: SessionMemory | None = None,
    long_term_memory: LongTermMemory | None = None,
    user_id: str | None = None,
) -> AgentResult:
    if not question or not question.strip():
        raise ValueError("question 不能为空")

    def _remember(answer: str) -> None:
        if session_memory is not None:
            session_memory.append("user", question)
            session_memory.append("assistant", answer)

    convo = list(history or [])
    if session_memory is not None:
        # 会话记忆作为 history 的唯一来源（已包含压缩摘要 + 最近消息）
        convo = session_memory.to_messages()
    ctx = dict(context or {})
    if long_term_memory is not None and user_id:
        facts = long_term_memory.recall(user_id, question)
        if facts:
            ctx["long_term_memory"] = facts
    async with KbqaClient(base_url=base_url, token=token) as client:
        route = route_question(question, convo) if enable_fast_path else "agent"
        if route == "fast":
            fast_result = await _run_fast_path(
                client, question, top_k,
                strict_rag=strict_rag,
                require_citations=require_citations,
            )
            if fast_result is not None:
                _remember(fast_result.answer)
                return fast_result

        current_question = question
        decide = decide_fn or make_decide(session_id=session_id)

        for attempt in range(max_verifier_retry + 1):
            collected: list[dict] = []
            registry = ToolRegistry()
            registry.register(make_retrieve_tool(client, top_k=top_k,
                                                 collected=collected))
            registry.register(make_calc_tool())
            registry.register(make_refuse_tool())
            for tool in extra_tools or []:
                registry.register(tool)

            state = await AgentRuntime(decide, registry).run(
                AgentState(
                    goal=current_question,
                    context=ctx,
                    history=convo,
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
                strict_rag=strict_rag,
                require_citations=require_citations,
            )
            log.info(
                "agent verifier attempt=%s action=%s reason=%s",
                attempt + 1,
                verdict.action,
                verdict.reason,
            )

            if verdict.action == "accept":
                _remember(state.answer)
                return AgentResult(
                    answer=state.answer,
                    citations=citations,
                    bad_citations=bad_citations,
                    sources=collected,
                    trace=state.trace,
                    attempts=attempt + 1,
                    route="agent",
                )

            if verdict.action != "retry" or attempt == max_verifier_retry:
                _remember(SAFE_REFUSAL)
                return AgentResult(
                    answer=SAFE_REFUSAL,
                    citations=[],
                    bad_citations=[],
                    sources=collected,
                    trace=state.trace,
                    attempts=attempt + 1,
                    refused=True,
                    route="agent",
                )

            current_question = (
                question
                + f"\n\n上一轮答案未通过校验：{verdict.reason}。"
                "请重新检索并修正：每个实质结论都必须使用本次检索返回的 [n] 引用，"
                "不得使用不存在的编号。"
            )

    raise AssertionError("unreachable")
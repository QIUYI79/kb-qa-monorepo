"""High-level RAG Agent runner.

Business Agents should normally call this instead of rebuilding the tool
registry and verifier loop. All knowledge access still crosses KbqaClient.
"""
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from .citations import check_citations, extract_citations
from .config import get_env
from .events import EventBus
from .kbqa_client import KbqaClient
from .llm import make_decide
from .mcp_tools import make_mcp_retrieve_tool, open_mcp_session
from .memory import LongTermMemory, SessionMemory
from .observability import (
    get_trace_id,
    new_trace_id,
    trace_context,
    trace_span,
)
from .router import route_question
from .runtime import AgentRuntime, AgentState, Tool, ToolRegistry
from .security import scan_payload
from .tools import make_calc_tool, make_refuse_tool, make_retrieve_tool
from .verifier import verify

log = logging.getLogger(__name__)

MAX_VERIFIER_RETRY = 1
SAFE_REFUSAL = "抱歉，本次问答未能获得可验证的依据。你可以补充相关资料、换一种问法，或稍后重试。"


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
    trace_id: str = ""
    stop_reason: str = ""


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
                stop_reason="no_hits",
            )
        log.warning("fast path 请求失败，回退 Agent 循环: %s", exc)
        return None

    answer = str(payload.get("answer") or "")
    sources = list(payload.get("sources") or [])
    citations = extract_citations(answer, len(sources))
    bad_citations = check_citations(answer, len(sources))
    with trace_span(
        "verifier.check",
        kind="verifier",
        component="agent_runtime",
        input={"stage": "fast_path", "answer": answer[:1000],
               "citations": citations, "n_sources": len(sources)},
    ) as vspan:
        verdict = verify(
            answer,
            citations,
            bad_citations,
            n_chunks=len(sources),
            hits=len(sources),
            strict_rag=strict_rag,
            require_citations=require_citations,
        )
        vspan.output = {"action": verdict.action, "reason": verdict.reason}
        vspan.attrs.update(verdict.meta)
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
        stop_reason="finished",
    )


async def _run_agent_loop(
    question: str,
    *,
    decide: Callable[..., Awaitable[dict]],
    top_k: int,
    max_steps: int,
    max_verifier_retry: int,
    context: dict,
    convo: list[dict[str, str]],
    extra_tools: list[Tool] | None,
    strict_rag: bool,
    require_citations: bool,
    retrieve_tool_factory: Callable[[list[dict]], Tool],
    remember: Callable[[str], None],
    event_bus: EventBus | None = None,
) -> AgentResult:
    """decide–act 循环 + verifier 重试；retrieve 工具由调用方决定 HTTP 或 MCP。"""
    current_question = question
    for attempt in range(max_verifier_retry + 1):
        collected: list[dict] = []
        registry = ToolRegistry()
        registry.register(retrieve_tool_factory(collected))
        registry.register(make_calc_tool())
        registry.register(make_refuse_tool())
        for tool in extra_tools or []:
            registry.register(tool)

        state = await AgentRuntime(
            decide, registry, event_bus=event_bus
        ).run(
            AgentState(
                goal=current_question,
                context=context,
                history=convo,
                max_steps=max_steps,
            )
        )
        citations = extract_citations(state.answer, len(collected))
        bad_citations = check_citations(state.answer, len(collected))
        with trace_span(
            "verifier.check",
            kind="verifier",
            component="agent_runtime",
            input={"stage": "agent", "attempt": attempt + 1,
                   "answer": state.answer[:1000],
                   "citations": citations, "n_sources": len(collected)},
        ) as vspan:
            verdict = verify(
                state.answer,
                citations,
                bad_citations,
                n_chunks=len(collected),
                hits=len(collected),
                strict_rag=strict_rag,
                require_citations=require_citations,
            )
            vspan.output = {"action": verdict.action, "reason": verdict.reason}
            vspan.attrs.update(verdict.meta)
        log.info(
            "agent verifier attempt=%s action=%s reason=%s",
            attempt + 1,
            verdict.action,
            verdict.reason,
        )

        if verdict.action == "accept":
            remember(state.answer)
            return AgentResult(
                answer=state.answer,
                citations=citations,
                bad_citations=bad_citations,
                sources=collected,
                trace=state.trace,
                attempts=attempt + 1,
                route="agent",
                stop_reason=state.stop_reason,
            )

        if verdict.action != "retry" or attempt == max_verifier_retry:
            remember(SAFE_REFUSAL)
            return AgentResult(
                answer=SAFE_REFUSAL,
                citations=[],
                bad_citations=[],
                sources=collected,
                trace=state.trace,
                attempts=attempt + 1,
                refused=True,
                route="agent",
                stop_reason=state.stop_reason or verdict.action,
            )

        current_question = (
            question
            + f"\n\n上一轮答案未通过校验：{verdict.reason}。"
            "请重新检索并修正：每个实质结论都必须使用本次检索返回的 [n] 引用，"
            "不得使用不存在的编号。"
        )
    raise AssertionError("unreachable")


async def _run_rag_agent(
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
    mcp_enabled: bool | None = None,
    event_bus: EventBus | None = None,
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
            if event_bus is not None:
                event_bus.publish("thinking", {"stage": "fast_path"})
            fast_result = await _run_fast_path(
                client, question, top_k,
                strict_rag=strict_rag,
                require_citations=require_citations,
            )
            if fast_result is not None:
                _remember(fast_result.answer)
                return fast_result

        decide = decide_fn or make_decide(session_id=session_id)
        use_mcp = (
            (get_env("MCP_ENABLED", "0") or "0").strip().lower()
            in ("1", "true", "yes", "on")
            if mcp_enabled is None
            else bool(mcp_enabled)
        )
        loop_kwargs = dict(
            decide=decide,
            top_k=top_k,
            max_steps=max_steps,
            max_verifier_retry=max_verifier_retry,
            context=ctx,
            convo=convo,
            extra_tools=extra_tools,
            strict_rag=strict_rag,
            require_citations=require_citations,
            remember=_remember,
            event_bus=event_bus,
        )

        if use_mcp:
            tenant_id = ""
            try:
                me = await client.whoami()
                tenant_id = str(me.get("tenant_id") or "").strip()
                if not tenant_id:
                    raise RuntimeError("whoami 未返回 tenant_id")
            except Exception as exc:  # noqa: BLE001 - 降级回 HTTP
                log.warning("MCP 不可用，回退 HTTP retrieve（解析 tenant 失败）: %s", exc)

            if tenant_id:
                cm = open_mcp_session()
                try:
                    session = await cm.__aenter__()
                except Exception as exc:  # noqa: BLE001 - 启动失败降级
                    log.warning("MCP 不可用，回退 HTTP retrieve（启动失败）: %s", exc)
                else:
                    try:
                        return await _run_agent_loop(
                            question,
                            **loop_kwargs,
                            retrieve_tool_factory=lambda collected: make_mcp_retrieve_tool(
                                session, tenant_id, top_k, collected,
                            ),
                        )
                    finally:
                        await cm.__aexit__(None, None, None)

        return await _run_agent_loop(
            question,
            **loop_kwargs,
            retrieve_tool_factory=lambda collected: make_retrieve_tool(
                client, top_k=top_k, collected=collected,
            ),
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
    mcp_enabled: bool | None = None,
    event_bus: EventBus | None = None,
) -> AgentResult:
    """Public entry: opens a trace context and records the root agent span."""
    trace_id = get_trace_id() or new_trace_id()
    with trace_context(trace_id, session_id=session_id, user_id=user_id):
        with trace_span(
            "agent.run",
            kind="agent",
            component="agent_runtime",
            input={
                "question": question,
                "top_k": top_k,
                "mode": (context or {}).get("mode"),
                "history_len": len(history or []),
                "has_session_memory": session_memory is not None,
                "has_long_term_memory": long_term_memory is not None,
            },
            attrs={"session_id": session_id, "user_id": user_id},
        ) as root:
            scan = scan_payload(question, context)
            with trace_span(
                "security.input_check",
                kind="security",
                component="agent_runtime",
                input={"sources": [s for s in scan.source.split(",") if s]},
                attrs={
                    "suspicious": scan.suspicious,
                    "patterns": list(scan.matches),
                    "sources": scan.source,
                    "alert": "direct_prompt_injection" if scan.suspicious else "",
                    "severity": "warning" if scan.suspicious else "info",
                },
            ):
                pass
            if scan.suspicious:
                log.warning(
                    "检测到疑似直接 Prompt 注入: patterns=%s sources=%s",
                    scan.matches, scan.source,
                )
            root.attrs["injection_suspected"] = scan.suspicious
            try:
                result = await _run_rag_agent(
                    question,
                    token,
                    base_url=base_url,
                    top_k=top_k,
                    max_steps=max_steps,
                    max_verifier_retry=max_verifier_retry,
                    context=context,
                    history=history,
                    enable_fast_path=enable_fast_path,
                    strict_rag=strict_rag,
                    require_citations=require_citations,
                    extra_tools=extra_tools,
                    decide_fn=decide_fn,
                    session_id=session_id,
                    session_memory=session_memory,
                    long_term_memory=long_term_memory,
                    user_id=user_id,
                    mcp_enabled=mcp_enabled,
                    event_bus=event_bus,
                )
            except Exception as exc:
                root.fail(f"{type(exc).__name__}: {exc}")
                raise
            result.trace_id = trace_id
            if event_bus is not None:
                event_bus.publish("final", {
                    "answer": result.answer,
                    "citations": result.citations,
                    "bad_citations": result.bad_citations,
                    "sources": result.sources,
                    "attempts": result.attempts,
                    "refused": result.refused,
                    "route": result.route,
                    "stop_reason": result.stop_reason,
                    "trace_id": trace_id,
                    "session_id": session_id or "",
                    "trace": result.trace,
                })
            root.output = {
                "answer": result.answer,
                "citations": result.citations,
                "bad_citations": result.bad_citations,
                "sources": result.sources,
                "route": result.route,
                "attempts": result.attempts,
                "refused": result.refused,
                "stop_reason": result.stop_reason,
                "trace": result.trace,
            }
            root.attrs.update({
                "route": result.route,
                "refused": result.refused,
                "attempts": result.attempts,
                "stop_reason": result.stop_reason,
                "n_sources": len(result.sources),
            })
            return result
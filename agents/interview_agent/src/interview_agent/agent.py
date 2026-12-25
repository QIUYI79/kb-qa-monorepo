"""Interview Agent business logic.

The Agent only defines its own context and delegates runtime concerns to the
shared package. It does not know about Chroma, embeddings, tenants, or SQL.
"""
from agent_runtime import AgentResult, EventBus, run_rag_agent
from agent_runtime.memory import SessionMemory

from .prompts import build_interview_instructions
from .questions import make_score_tool, make_question_tool


async def answer(
    question: str,
    token: str,
    *,
    base_url: str | None = None,
    top_k: int = 3,
    history: list[dict[str, str]] | None = None,
    mode: str = "qa",
    role: str = "",
    resume: str = "",
    job_description: str = "",
    max_steps: int = 6,
    session_id: str | None = None,
    user_id: str | None = None,
    session_memory: SessionMemory | None = None,
    event_bus: EventBus | None = None,
) -> AgentResult:
    mode = "mock" if mode == "mock" else "qa"
    context = {
        "agent": "interview_agent",
        "domain": "interview-preparation",
        "mode": mode,
        "instructions": build_interview_instructions(mode),
    }
    if role.strip():
        context["role"] = role.strip()
    if resume.strip():
        context["resume"] = resume.strip()
    if job_description.strip():
        context["job_description"] = job_description.strip()

    return await run_rag_agent(
        question,
        token,
        base_url=base_url,
        top_k=top_k,
        history=history,
        context=context,
        enable_fast_path=(mode == "qa"),
        strict_rag=(mode == "qa"),
        require_citations=(mode == "qa"),
        extra_tools=[make_question_tool(), make_score_tool()],
        max_steps=max_steps,
        session_id=session_id,
        user_id=user_id,
        session_memory=session_memory,
        event_bus=event_bus,
    )
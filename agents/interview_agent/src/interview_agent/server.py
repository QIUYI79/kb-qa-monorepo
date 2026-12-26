"""FastAPI HTTP service and static chat UI for interview_agent."""
import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from agent_runtime.config import ConfigError, validate_agent_config
from agent_runtime.events import EventBus, encode_sse
from agent_runtime.observability import (
    get_session_id,
    get_trace_id,
    get_user_id,
    new_trace_id,
    trace_context,
    trace_identity,
    trace_span,
)

from .agent import answer
from .clarify import detect_clarification
from .sessions import build_session_store

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"
_sessions = build_session_store()


def reset_sessions() -> None:
    """测试/本地清空当前会话存储（Redis 模式只删本应用前缀下的 key）。"""
    _sessions.clear()


def _persist_session(session_id: str, memory) -> None:
    """回答结束后落一次会话记忆；存储失败不阻断本轮响应。"""
    try:
        _sessions.save(session_id, memory)
    except Exception as exc:  # noqa: BLE001 - 会话持久化不阻断对话
        log.warning("保存会话记忆失败（不影响本轮响应）: %s", type(exc).__name__)


def _prepare_session(req: "AgentChatIn"):
    raw_session_id = (req.session_id or get_session_id() or "").strip()
    session_id = raw_session_id or f"sess_{uuid.uuid4().hex[:16]}"
    seed_history = [item.model_dump() for item in req.history]
    memory = _sessions.get_or_create(session_id, seed_messages=seed_history)
    return session_id, seed_history, memory


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1, max_length=8000)


class AgentChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    jwt_token: str = Field(min_length=1)
    history: list[ChatMessage] = Field(default_factory=list)
    top_k: int = Field(default=3, ge=1, le=10)
    mode: Literal["qa", "mock"] = "qa"
    role: str = Field(default="", max_length=120)
    resume: str = Field(default="", max_length=12000)
    job_description: str = Field(default="", max_length=12000)
    session_id: str | None = Field(default=None, max_length=128)
    user_id: str | None = Field(default=None, max_length=128)

    @field_validator("question")
    @classmethod
    def question_must_have_content(cls, v: str) -> str:
        """strip 后不能为空，也不能全是标点（例如 "？？？"）。"""
        v = v.strip()
        if not v:
            raise ValueError("question 不能为空")
        if not any(ch.isalnum() for ch in v):
            raise ValueError("question 不能全是标点符号")
        return v


class SourceOut(BaseModel):
    chunk_id: str
    score: float


class AgentChatOut(BaseModel):
    answer: str
    citations: list[int]
    bad_citations: list[int]
    sources: list[SourceOut]
    attempts: int
    refused: bool
    route: str
    trace: list[dict]
    trace_id: str = ""
    session_id: str = ""
    needs_clarification: bool = False


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        """启动时校验必需配置；缺 Key/非法配置时 fail-fast，不打印值。"""
        report = validate_agent_config()
        for item in report.warnings:
            log.warning("配置提醒 %s: %s", item.name, item.message)
        if not report.ok:
            raise ConfigError(report)
        yield

    app = FastAPI(title="Interview Agent", version="0.1.0", lifespan=lifespan)

    # The chat page is static and uses Bearer JWT in the request body, not cookies.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def trace_middleware(request, call_next):
        trace_id = request.headers.get("X-Trace-Id") or new_trace_id()
        session_id = request.headers.get("X-Session-Id")
        user_id = request.headers.get("X-User-Id")
        with trace_context(trace_id, session_id=session_id, user_id=user_id):
            with trace_span(
                "http.request",
                kind="http",
                component="interview_agent",
                input={"method": request.method, "path": request.url.path},
                attrs={"method": request.method, "path": request.url.path},
            ) as span:
                try:
                    response = await call_next(request)
                except Exception as exc:
                    span.fail(f"{type(exc).__name__}: {exc}")
                    raise
                span.attrs["status_code"] = response.status_code
                span.output = {"status_code": response.status_code}
                response.headers["X-Trace-Id"] = trace_id
                return response

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    @app.get("/chat", include_in_schema=False)
    def chat_page():
        return FileResponse(STATIC_DIR / "chat.html")

    @app.get("/chat/stream-demo", tags=["agent"])
    async def chat_stream_demo():
        """SSE 协议格式演示：不接模型，只把 5 段事件逐段推出去。"""

        async def event_stream():
            for n in range(1, 6):
                payload = json.dumps(
                    {"n": n, "text": f"第 {n} 段"}, ensure_ascii=False
                )
                yield f"data: {payload}\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.post("/agent/chat", response_model=AgentChatOut, tags=["agent"])
    async def agent_chat(req: AgentChatIn):
        trace_id = get_trace_id() or new_trace_id()
        session_id, seed_history, session_memory = _prepare_session(req)
        with trace_identity(
            session_id,
            req.user_id or get_user_id(),
        ):
            with trace_span(
                "agent.chat",
                kind="http",
                component="interview_agent",
                input={"question": req.question, "mode": req.mode,
                       "top_k": req.top_k, "history_len": len(req.history)},
                attrs={"mode": req.mode, "session_id": session_id,
                       "user_id": req.user_id,
                       "has_session_memory": True},
            ) as span:
                clarify = detect_clarification(
                    req.question,
                    mode=req.mode,
                    role=req.role,
                    resume=req.resume,
                    job_description=req.job_description,
                    history=seed_history,
                )
                if clarify:
                    span.output = {
                        "answer": clarify,
                        "route": "clarify",
                        "needs_clarification": True,
                        "session_id": session_id,
                    }
                    span.attrs.update({
                        "route": "clarify",
                        "needs_clarification": True,
                    })
                    return AgentChatOut(
                        answer=clarify,
                        citations=[],
                        bad_citations=[],
                        sources=[],
                        attempts=0,
                        refused=False,
                        route="clarify",
                        trace=[],
                        trace_id=trace_id,
                        session_id=session_id,
                        needs_clarification=True,
                    )
                result = await answer(
                    req.question,
                    req.jwt_token,
                    top_k=req.top_k,
                    history=seed_history,
                    mode=req.mode,
                    role=req.role,
                    resume=req.resume,
                    job_description=req.job_description,
                    session_id=session_id,
                    user_id=req.user_id,
                    session_memory=session_memory,
                )
                _persist_session(session_id, session_memory)
                span.output = {
                    "answer": result.answer,
                    "citations": result.citations,
                    "bad_citations": result.bad_citations,
                    "route": result.route,
                    "refused": result.refused,
                    "attempts": result.attempts,
                    "trace_id": result.trace_id,
                    "session_id": session_id,
                }
                span.attrs.update({
                    "route": result.route,
                    "refused": result.refused,
                    "attempts": result.attempts,
                    "stop_reason": result.stop_reason,
                })
                return AgentChatOut(
                    answer=result.answer,
                    citations=result.citations,
                    bad_citations=result.bad_citations,
                    sources=result.sources,
                    attempts=result.attempts,
                    refused=result.refused,
                    route=result.route,
                    trace=result.trace,
                    trace_id=result.trace_id or trace_id,
                    session_id=session_id,
                )

    @app.post("/agent/chat/stream", tags=["agent"])
    async def agent_chat_stream(req: AgentChatIn):
        """SSE 版 /agent/chat：推送 thinking/tool_call/tool_result/final 事件。"""
        trace_id = get_trace_id() or new_trace_id()
        session_id, seed_history, session_memory = _prepare_session(req)
        user_id = req.user_id or get_user_id()
        bus = EventBus()
        queue = bus.subscribe()

        async def produce() -> None:
            with trace_context(trace_id, session_id=session_id, user_id=user_id):
                with trace_identity(session_id, user_id):
                    with trace_span(
                        "agent.chat.stream",
                        kind="http",
                        component="interview_agent",
                        input={"question": req.question, "mode": req.mode,
                               "top_k": req.top_k, "history_len": len(req.history)},
                        attrs={"mode": req.mode, "session_id": session_id,
                               "user_id": req.user_id,
                               "has_session_memory": True},
                    ) as span:
                        try:
                            clarify = detect_clarification(
                                req.question,
                                mode=req.mode,
                                role=req.role,
                                resume=req.resume,
                                job_description=req.job_description,
                                history=seed_history,
                            )
                            if clarify:
                                bus.publish("thinking", {"stage": "clarify"}, step=0)
                                bus.publish("final", {
                                    "answer": clarify,
                                    "citations": [],
                                    "bad_citations": [],
                                    "sources": [],
                                    "attempts": 0,
                                    "refused": False,
                                    "route": "clarify",
                                    "stop_reason": "clarify",
                                    "trace_id": trace_id,
                                    "session_id": session_id,
                                    "trace": [],
                                    "needs_clarification": True,
                                })
                                span.output = {
                                    "answer": clarify,
                                    "route": "clarify",
                                    "needs_clarification": True,
                                    "session_id": session_id,
                                }
                                span.attrs.update({
                                    "route": "clarify",
                                    "needs_clarification": True,
                                })
                                return
                            result = await answer(
                                req.question,
                                req.jwt_token,
                                top_k=req.top_k,
                                history=seed_history,
                                mode=req.mode,
                                role=req.role,
                                resume=req.resume,
                                job_description=req.job_description,
                                session_id=session_id,
                                user_id=req.user_id,
                                session_memory=session_memory,
                                event_bus=bus,
                            )
                            _persist_session(session_id, session_memory)
                            span.output = {
                                "answer": result.answer,
                                "citations": result.citations,
                                "route": result.route,
                                "refused": result.refused,
                                "attempts": result.attempts,
                                "trace_id": result.trace_id,
                                "session_id": session_id,
                            }
                            span.attrs.update({
                                "route": result.route,
                                "refused": result.refused,
                                "attempts": result.attempts,
                                "stop_reason": result.stop_reason,
                            })
                        except Exception as exc:
                            span.fail(f"{type(exc).__name__}: {exc}")
                            bus.publish("error", {
                                "stage": "stream",
                                "message": f"{type(exc).__name__}: {exc}",
                            })
                        finally:
                            bus.close()

        async def event_stream():
            task = asyncio.create_task(produce())
            try:
                while True:
                    event = await queue.get()
                    if event is None:
                        break
                    yield encode_sse(event)
                await task
            except asyncio.CancelledError:
                task.cancel()
                raise
            finally:
                bus.unsubscribe(queue)
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run("interview_agent.server:app", host="127.0.0.1", port=8001)


if __name__ == "__main__":
    main()
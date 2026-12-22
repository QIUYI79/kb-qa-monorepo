"""FastAPI HTTP service and static chat UI for interview_agent."""
import asyncio
import json
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .agent import answer

STATIC_DIR = Path(__file__).resolve().parent / "static"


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


def create_app() -> FastAPI:
    app = FastAPI(title="Interview Agent", version="0.1.0")

    # The chat page is static and uses Bearer JWT in the request body, not cookies.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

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
        result = await answer(
            req.question,
            req.jwt_token,
            top_k=req.top_k,
            history=[item.model_dump() for item in req.history],
            mode=req.mode,
            role=req.role,
            resume=req.resume,
            job_description=req.job_description,
        )
        return AgentChatOut(
            answer=result.answer,
            citations=result.citations,
            bad_citations=result.bad_citations,
            sources=result.sources,
            attempts=result.attempts,
            refused=result.refused,
            route=result.route,
            trace=result.trace,
        )

    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run("interview_agent.server:app", host="127.0.0.1", port=8001)


if __name__ == "__main__":
    main()
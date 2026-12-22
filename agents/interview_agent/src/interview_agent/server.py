"""FastAPI HTTP service and static chat UI for interview_agent."""
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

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
"""HTTP client for the kb-qa v1 RAG API.

The client intentionally has no ``tenant_id`` argument. kb-qa derives the
tenant from the Bearer JWT, so business Agents cannot override it.
"""
from typing import Any

import httpx

from .config import get_env


class KbqaClient:
    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        *,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = (base_url or get_env("KB_QA_BASE_URL")
                          or "http://127.0.0.1:8000").rstrip("/")
        token = token or get_env("KB_QA_TOKEN")
        if not token:
            raise ValueError("缺少 KB_QA_TOKEN：业务 Agent 必须携带用户 JWT")
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers=self._headers,
            timeout=timeout,
            transport=transport,
        )

    async def _post(self, path: str, payload: dict[str, Any]) -> dict:
        resp = await self._client.post(path, json=payload)
        if resp.status_code != 200:
            detail = resp.text[:300]
            raise RuntimeError(f"kb-qa {path} 请求失败 {resp.status_code}: {detail}")
        return resp.json()

    async def retrieve(self, question: str, top_k: int = 3) -> dict:
        if not question or not question.strip():
            raise ValueError("question 不能为空")
        if top_k < 1 or top_k > 10:
            raise ValueError("top_k 必须在 1..10 之间")
        return await self._post(
            "/api/v1/retrieve",
            {"question": question, "top_k": top_k},
        )

    async def rag_answer(self, question: str, top_k: int = 3) -> dict:
        if not question or not question.strip():
            raise ValueError("question 不能为空")
        if top_k < 1 or top_k > 10:
            raise ValueError("top_k 必须在 1..10 之间")
        return await self._post(
            "/api/v1/rag/answer",
            {"question": question, "top_k": top_k},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "KbqaClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

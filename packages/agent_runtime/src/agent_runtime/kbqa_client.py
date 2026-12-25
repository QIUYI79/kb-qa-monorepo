"""HTTP client for the kb-qa v1 RAG API.

The client intentionally has no ``tenant_id`` argument. kb-qa derives the
tenant from the Bearer JWT, so business Agents cannot override it.
"""
from typing import Any

import httpx

from .config import get_env
from .observability import trace_headers, trace_span
from .security import redact_secrets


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
        with trace_span(
            "http.kbqa",
            kind="http",
            component="agent_runtime",
            input={"method": "POST", "path": path, "payload": payload},
            attrs={"path": path},
        ) as span:
            headers = {**self._headers, **trace_headers()}
            resp = await self._client.post(path, json=payload, headers=headers)
            if resp.status_code != 200:
                detail = redact_secrets(resp.text[:300])
                msg = f"kb-qa {path} 请求失败 {resp.status_code}: {detail}"
                span.fail(msg)
                span.attrs["status_code"] = resp.status_code
                raise RuntimeError(msg)
            data = resp.json()
            span.attrs["status_code"] = resp.status_code
            span.output = {
                "status_code": resp.status_code,
                "keys": sorted(data.keys()) if isinstance(data, dict) else [],
                "hits": len(data.get("hits", [])) if isinstance(data, dict) else None,
                "sources": len(data.get("sources", [])) if isinstance(data, dict) else None,
            }
            return data

    async def _get(self, path: str) -> dict:
        with trace_span(
            "http.kbqa",
            kind="http",
            component="agent_runtime",
            input={"method": "GET", "path": path},
            attrs={"path": path},
        ) as span:
            headers = {**self._headers, **trace_headers()}
            resp = await self._client.get(path, headers=headers)
            if resp.status_code != 200:
                detail = redact_secrets(resp.text[:300])
                msg = f"kb-qa {path} 请求失败 {resp.status_code}: {detail}"
                span.fail(msg)
                span.attrs["status_code"] = resp.status_code
                raise RuntimeError(msg)
            data = resp.json()
            span.attrs["status_code"] = resp.status_code
            span.output = {
                "status_code": resp.status_code,
                "keys": sorted(data.keys()) if isinstance(data, dict) else [],
            }
            return data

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

    async def whoami(self) -> dict:
        """当前 JWT 对应的用户与 tenant；tenant 由 kb-qa 服务端查库得出。"""
        return await self._get("/api/auth/me")

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "KbqaClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

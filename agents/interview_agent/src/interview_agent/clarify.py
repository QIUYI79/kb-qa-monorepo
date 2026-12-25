"""Deterministic clarification rules (no LLM call).

第六章「澄清机制」：信息不足时先追问，不靠模型瞎猜。
只拦截少量明确的宽泛/缺参场景，正常知识问答不命中。
"""
from __future__ import annotations

_MOCK_START_HINTS = (
    "开始面试", "开始模拟面试", "模拟面试", "面试开始", "开始模拟",
    "来一道", "出题", "开始吧", "来吧",
)

_VAGUE_QA = frozenset({
    "帮我准备一下", "帮我准备", "帮我准备面试", "我要准备面试",
    "我该怎么准备", "怎么准备面试", "准备面试", "我要面试",
    "帮我看看简历", "帮我看看我的简历", "帮我优化简历",
})


def _compact(text: str) -> str:
    return (text or "").strip().rstrip("？?。.!！~～ ")


def detect_clarification(
    question: str,
    *,
    mode: str,
    role: str = "",
    resume: str = "",
    job_description: str = "",
    history: list[dict] | None = None,
) -> str | None:
    """Return a clarification prompt, or None when the request can proceed."""
    text = (question or "").strip()
    if not text:
        return None
    compact = _compact(text)

    if mode == "mock":
        has_profile = any(x.strip() for x in (role, resume, job_description))
        if not has_profile and not history and any(h in text for h in _MOCK_START_HINTS):
            return (
                "开始模拟面试前，请先告诉我你的目标岗位（例如「AI 应用开发实习」"
                "或「Python 后端」），也可以粘贴简历摘要或岗位 JD，我再按岗位针对性提问。"
            )
        return None

    if not role.strip() and not history and compact in _VAGUE_QA:
        return (
            "你想准备哪方面？请补充目标岗位（如 Python 后端 / AI 应用开发），"
            "或想练的知识点（如 RAG、FastAPI、Redis）；也可以粘贴 JD 或简历摘要。"
        )
    return None
"""Zero-cost routing heuristic for simple vs multi-hop questions."""
MULTI_HOP_MARKERS = (
    "比较", "区别", "分别", "各自", "以及", "还有", "同时",
    "列出所有", "哪些不同", "相比",
)
FOLLOW_UP_MARKERS = (
    "它", "这个", "那个", "上述", "前面", "刚才", "继续", "再详细", "再说",
)


def is_simple(question: str) -> bool:
    text = (question or "").strip()
    if not text:
        return True
    if text.startswith("那"):
        return False
    if len(text) > 40:
        return False
    if text.count("?") + text.count("？") > 1:
        return False
    if any(marker in text for marker in MULTI_HOP_MARKERS):
        return False
    if any(marker in text for marker in FOLLOW_UP_MARKERS):
        return False
    return True


def route_question(question: str, history: list[dict] | None = None) -> str:
    """Return ``"fast"`` for a standalone simple question, otherwise ``"agent"``.

    Any non-empty conversation history goes through the agent loop so the model
    can resolve follow-up references with the injected history.
    """
    if history:
        return "agent"
    return "fast" if is_simple(question) else "agent"
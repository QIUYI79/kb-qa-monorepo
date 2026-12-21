"""Zero-cost routing heuristic for simple vs multi-hop questions."""
MULTI_HOP_MARKERS = (
    "比较", "区别", "分别", "各自", "以及", "还有", "同时",
    "列出所有", "哪些不同", "相比",
)


def is_simple(question: str) -> bool:
    text = (question or "").strip()
    if not text:
        return True
    if len(text) > 40:
        return False
    if text.count("?") + text.count("？") > 1:
        return False
    if any(marker in text for marker in MULTI_HOP_MARKERS):
        return False
    return True
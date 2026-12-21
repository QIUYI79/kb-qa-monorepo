"""splitter: 纯函数，滑动窗口分块。零依赖，可单测。"""


def split(text: str, size: int = 200, overlap: int = 50) -> list[str]:
    """按 size 切分，相邻块重叠 overlap 个字符。

    overlap 必须小于 size，否则指针不前进会死循环。
    末尾不足 size 的碎片保留，不丢弃。
    """
    if size <= 0:
        raise ValueError(f"size({size}) 必须为正数")
    if overlap < 0:
        raise ValueError(f"overlap({overlap}) 不能为负")
    if overlap >= size:
        raise ValueError(f"overlap({overlap}) 必须小于 size({size})")

    chunks = []
    start = 0
    while start < len(text):
        chunks.append(text[start:start + size])
        start += size - overlap
    return chunks

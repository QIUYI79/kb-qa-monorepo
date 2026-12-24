"""splitter: 纯函数，两种切分策略 + 父子块。零依赖，可单测。

- split: 定长滑窗（原实现，默认策略）
- split_markdown: markdown 递归（标题→段落→行→句→字符），标题跟着正文走
- split_parent_child: 父块（大上下文）里切子块（检索单元），返回 child→parent 映射
"""
import re

_HEADING = re.compile(r"^#{1,6}\s+\S")
# 递归切分时的分隔优先级：空行段落 → 换行 → 中文句末 → 英文句末/空白
_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", ". ", "! ", "? ", "; "]


def _check(size: int, overlap: int) -> None:
    if size <= 0:
        raise ValueError(f"size({size}) 必须为正数")
    if overlap < 0:
        raise ValueError(f"overlap({overlap}) 不能为负")
    if overlap >= size:
        raise ValueError(f"overlap({overlap}) 必须小于 size({size})")


def split(text: str, size: int = 200, overlap: int = 50) -> list[str]:
    """按 size 切分，相邻块重叠 overlap 个字符。

    overlap 必须小于 size，否则指针不前进会死循环。
    末尾不足 size 的碎片保留，不丢弃。
    """
    _check(size, overlap)

    chunks = []
    start = 0
    while start < len(text):
        chunks.append(text[start:start + size])
        start += size - overlap
    return chunks


# ───────────────────────── markdown 递归 ─────────────────────────

def _split_sections(text: str) -> list[str]:
    """按标题行切 section；标题行跟着它后面的正文。没有标题就是一整个 section。"""
    sections: list[str] = []
    cur: list[str] = []
    for line in text.splitlines(keepends=True):
        if _HEADING.match(line) and cur:
            sections.append("".join(cur).strip())
            cur = [line]
        else:
            cur.append(line)
    if cur:
        sections.append("".join(cur).strip())
    return [s for s in sections if s]


def _split_piece(piece: str, size: int, seps: list[str]) -> list[str]:
    """递归切：当前分隔符切不开（还有片段 > size）就换下一级分隔符；到最后硬切。"""
    if len(piece) <= size:
        return [piece]
    if not seps:
        return [piece[i:i + size] for i in range(0, len(piece), size)]
    sep, rest = seps[0], seps[1:]
    parts = piece.split(sep)
    out: list[str] = []
    for i, part in enumerate(parts):
        seg = part + (sep if i < len(parts) - 1 else "")
        if not seg.strip():
            continue
        if len(seg) <= size:
            out.append(seg)
        else:
            out.extend(_split_piece(seg, size, rest))
    return out


def _merge(parts: list[str], size: int, overlap: int) -> list[str]:
    """相邻小片段合并到 ≤ size；块与块之间保留上一块尾部 overlap 字符。"""
    chunks: list[str] = []
    cur = ""
    for part in parts:
        if not cur:
            cur = part
        elif len(cur) + len(part) <= size:
            cur += part
        else:
            chunks.append(cur)
            tail = cur[-overlap:] if overlap > 0 else ""
            cur = (tail + part) if len(tail) + len(part) <= size else part
    if cur:
        chunks.append(cur)
    return [c.strip() for c in chunks if c.strip()]


def split_markdown(text: str, size: int = 200, overlap: int = 50) -> list[str]:
    """markdown 递归切分：先按标题分节，节内按段落/行/句递归，再合并到 size。"""
    _check(size, overlap)
    if not text or not text.strip():
        return []
    chunks: list[str] = []
    for section in _split_sections(text):
        parts = _split_piece(section, size, _SEPARATORS)
        chunks.extend(_merge(parts, size, overlap))
    return chunks


def split_parent_child(text: str, parent_size: int = 800, child_size: int = 200,
                       overlap: int = 50) -> list[dict]:
    """父子块：先切父块（大），每个父块再切子块（小，检索单元）。

    返回 [{"child": str, "parent": str, "parent_index": int}, ...]。
    检索用 child 命中，生成时把 parent 放进上下文（父块信息更完整）。
    """
    if child_size > parent_size:
        raise ValueError(f"child_size({child_size}) 必须小于等于 parent_size({parent_size})")
    parents = split_markdown(text, size=parent_size, overlap=0)
    items: list[dict] = []
    for pi, parent in enumerate(parents):
        for child in split_markdown(parent, size=child_size, overlap=overlap):
            items.append({"child": child, "parent": parent, "parent_index": pi})
    return items
"""Heuristic verifier: accept / retry / refuse.

This is a gate, not a scorer. It validates that an answer has usable citations
and that those citations point at retrieved chunks.
"""
import re
from dataclasses import dataclass, field

REFUSE_PHRASES_STRONG = (
    "无法从给定资料回答",
    "无法根据资料回答",
    "无法根据给定资料回答",
    "知识库未包含",
    "资料中没有提及",
    "资料中未提及",
    "未找到相关信息",
    "检索结果为空",
)
REFUSE_PHRASES_WEAK = ("没有相关信息", "无法回答", "没有找到")
REFUSE_MAX_LEN = 200

_LEADING_NOISE = re.compile(r'^[\s\*#>\-—~`"\'（(【「\[\u3000]+')
_TRAILING_NOISE = re.compile(r'[\s\*#>\-—~`"\'）)】」\]\u3000]+$')
_LEADING_FILLER = re.compile(
    r"^(很抱歉|对不起|不好意思|很遗憾|抱歉"
    r"|根据检索结果|根据资料|根据知识库|经查询|经检索|经查|根据)"
    r"[，,。\s：:]*"
)
_SUBSTANTIVE = re.compile(r"[\u4e00-\u9fa5a-zA-Z0-9]")


@dataclass
class Verdict:
    action: str
    reason: str
    meta: dict = field(default_factory=dict)


def _normalize_head(answer: str) -> str:
    text = answer.strip()
    previous = None
    while previous != text:
        previous = text
        text = _LEADING_NOISE.sub("", text)
        text = _LEADING_FILLER.sub("", text)
    return _TRAILING_NOISE.sub("", text).strip().lower()


def _is_empty_answer(answer: str) -> bool:
    if not answer:
        return True
    return _SUBSTANTIVE.search(answer) is None


def _detect_refuse(answer: str) -> bool:
    if _is_empty_answer(answer):
        return True
    head = _normalize_head(answer)
    if not head:
        return True
    if any(head.startswith(phrase) for phrase in REFUSE_PHRASES_STRONG):
        return True
    if len(answer) <= REFUSE_MAX_LEN:
        if any(head.startswith(phrase) for phrase in REFUSE_PHRASES_WEAK):
            return True
    return False


def verify(answer: str, citations: list[int], bad_citations: list[int],
           n_chunks: int, hits: int, *, strict_rag: bool = True,
           require_citations: bool = True) -> Verdict:
    meta = {
        "hits": hits,
        "n_chunks": n_chunks,
        "n_citations": len(citations),
        "n_bad": len(bad_citations),
    }
    if _is_empty_answer(answer):
        return Verdict("refuse", "答案为空", meta)
    if hits == 0 and strict_rag:
        return Verdict("refuse", "检索无结果", meta)
    if bad_citations:
        meta["bad"] = sorted(set(bad_citations))
        return Verdict("retry", f"引用越界: {sorted(set(bad_citations))}", meta)
    if not citations:
        if _detect_refuse(answer):
            return Verdict("refuse", "模型判定资料不足", meta)
        if not require_citations:
            return Verdict("accept", "非 RAG 模式允许无引用", meta)
        return Verdict("retry", "答案未标注引用", meta)
    invalid = set(citations) - set(range(1, n_chunks + 1))
    if invalid:
        meta["bad"] = sorted(invalid)
        return Verdict("retry", f"引用越界: {sorted(invalid)}", meta)
    return Verdict("accept", "引用合法", meta)
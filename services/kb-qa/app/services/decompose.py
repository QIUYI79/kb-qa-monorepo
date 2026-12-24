"""decompose: 多跳/对比问题 → 多个检索子查询。

QUERY_DECOMPOSE=1 开启；只对带对比/并列线索的问题触发（should_decompose）。
LLM 输出 JSON 数组（2–4 条）；解析失败 / 条数不合法 / 调用异常 → 回退 [question]，
绝不阻断检索。QUERY_DECOMPOSE_ALL=1 时所有问题都拆（对比实验用）。
"""
import json
import os
import re

_SYSTEM = (
    "你是检索问题拆解器。把用户的多跳或对比问题拆成 2 到 4 个独立的检索子查询，"
    "每个子查询要能单独拿去检索知识库。"
    "只输出一个 JSON 字符串数组，例如 [\"子查询1\", \"子查询2\"]，不要任何解释。"
)

_HINT = re.compile(r"(和|与|以及|分别|区别|各自|对比|比较|还是|不同点|有什么不同)")


def enabled() -> bool:
    return os.environ.get("QUERY_DECOMPOSE", "0") == "1"


def should_decompose(question: str) -> bool:
    if os.environ.get("QUERY_DECOMPOSE_ALL", "0") == "1":
        return True
    q = (question or "").strip()
    return len(q) >= 10 and bool(_HINT.search(q))


def _parse_list(text: str) -> list[str] | None:
    """从 LLM 输出里解析 JSON 数组并校验 2–4 条非空字符串。

    先整段 json.loads（对象/其它类型直接拒绝 → None）；失败再截首尾中括号兜底
    （应对「好的：[...]」这类前后带废话的输出）。
    """
    if not text:
        return None
    t = text.strip()
    data = None
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("["), t.rfind("]")
        if i == -1 or j == -1 or j <= i:
            return None
        try:
            data = json.loads(t[i:j + 1])
        except json.JSONDecodeError:
            return None
    if not isinstance(data, list):
        return None
    items = [x.strip() for x in data if isinstance(x, str) and x.strip()]
    if not (2 <= len(items) <= 4):
        return None
    return items


def decompose(question: str, llm=None) -> list[str]:
    """返回子查询列表；未开启 / 不该拆 / 失败都返回 [question]。"""
    if not enabled() or not should_decompose(question):
        return [question]
    try:
        if llm is None:
            from app.services.generator import ChatClient
            llm = ChatClient(timeout=15.0, feature="decompose")
        out = llm.chat(
            [{"role": "system", "content": _SYSTEM},
             {"role": "user", "content": question}],
            temperature=0,
        )
    except Exception:
        return [question]
    return _parse_list(out) or [question]
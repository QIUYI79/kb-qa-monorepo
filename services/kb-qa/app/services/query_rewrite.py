"""query_rewrite: 口语化提问 -> 正式检索查询。失败时回退原问题，绝不阻断检索。

条件触发（QUERY_REWRITE=1 开启改写，默认只对口语化问题触发）：
正式问题跳过改写，省一次 LLM 调用，把延迟压回基线附近。
QUERY_REWRITE_ALL=1 时所有问题都改写（做对比实验用）。
"""
import os
import re

_SYSTEM = (
    "你是检索查询改写器。把用户口语化、省略、带错别字的问题，改写成一句正式、"
    "信息完整的检索查询，保留原意，补全省略的主语和关键术语。"
    "只输出改写后的查询本身，不要解释，不要加引号。"
)

_COLLOQUIAL = re.compile(
    r"(咋|咋整|咋办|咋回事|啥|为啥|咋样|呢$|啊$|吧$|嘛|老是|记不住|蹦出来|转圈圈|瞎编|套话)"
)
_TECH = re.compile(
    r"(RAG|Agent|MCP|JWT|SSE|Embedding|Function Calling|ReAct|LangGraph|Chroma|"
    r"FastAPI|Redis|Celery|chunk|overlap|token|prompt|hit@|BM25|rerank|向量|检索|"
    r"分块|租户|引用|评测|幻觉|注入|记忆|上下文|流式|延迟|幂等|超时)",
    re.IGNORECASE,
)

def enabled() -> bool:
    return os.environ.get("QUERY_REWRITE", "0") == "1"

def should_rewrite(question: str) -> bool:
    if os.environ.get("QUERY_REWRITE_ALL", "0") == "1":
        return True
    q = question.strip()
    if _COLLOQUIAL.search(q):
        return True
    if len(q) <= 12 and not _TECH.search(q):
        return True
    return False

def rewrite(question: str, llm=None) -> str:
    if not enabled() or not should_rewrite(question):
        return question
    try:
        if llm is None:
            from app.config import get_env
            from app.services.generator import ChatClient
            # 2.7：改写是简单任务，可单独指定便宜小模型；没设就回退 LLM_MODEL
            rewrite_model = (get_env("REWRITE_MODEL") or "").strip() or None
            llm = ChatClient(model=rewrite_model, timeout=15.0,
                             feature="rewrite")
        out = llm.chat(
            [{"role": "system", "content": _SYSTEM},
             {"role": "user", "content": question}],
            temperature=0,
        ).strip().strip('"').strip()
        return out or question
    except Exception:
        return question


# ───────────────────────── HyDE（假想答案检索） ─────────────────────────
# 先让 LLM 写一段「假想的答案文档」，拿它去检索：短问题/口语问题缺关键词，
# 假想答案能补上文档里会出现的那类术语，拉近 query 与文档的向量距离。
_HYDE_SYSTEM = (
    "你是检索用的假设答案生成器。针对用户问题写一段 100 字以内、"
    "像知识库文档一样的说明文字，尽量包含可能出现在文档里的关键术语。"
    "只输出这段文字本身，不要解释，不要加标题。"
)


def hyde_enabled() -> bool:
    return os.environ.get("HYDE", "0") == "1"


def hyde(question: str, llm=None) -> str:
    """HYDE=1 时生成假想答案段落；关闭 / 失败返回空串（调用方回退原问题）。"""
    if not hyde_enabled():
        return ""
    try:
        if llm is None:
            from app.services.generator import ChatClient
            llm = ChatClient(timeout=15.0, feature="hyde")
        out = llm.chat(
            [{"role": "system", "content": _HYDE_SYSTEM},
             {"role": "user", "content": question}],
            temperature=0.3,
            max_tokens=256,
        ).strip().strip('"').strip()
        return out
    except Exception:
        return ""

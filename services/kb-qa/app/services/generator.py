"""LLM 生成回答逻辑"""
"""generator: 检索片段 + 问题 → 带 [n] 引用的答案。"""
import logging
import re
import time

import httpx

from app.config import get_api_key, get_env
from app.core.trace import trace_span
from app.services.llm_call_log import log_llm_call

log = logging.getLogger(__name__)

_SYSTEM = (
    "你是企业知识库问答助手。只能依据用户提供的资料回答；"
    "资料中没有的信息，直接回答“资料中未提及”，不要编造。"
    "回答时必须在每个结论后用 [1] [2] 这样的编号标注依据。"
)

# A/B 的 strict 版本：更强调拒答时不要带无关引用，回答更短。
_SYSTEM_STRICT = (
    "你是企业知识库问答助手。只能依据用户提供的资料回答；"
    "资料中没有的信息，直接回答“资料中未提及”，不要编造，也不要标注任何引用编号。"
    "资料中有答案时，简明分点回答，并在每个结论后用 [1] [2] 这样的编号标注依据，"
    "编号只能来自上面资料；不要输出资料之外的推测。"
)


def _system_prompt() -> str:
    return _SYSTEM_STRICT if get_env("PROMPT_VARIANT", "baseline") == "strict" else _SYSTEM

_USER_TMPL = """资料：
{context}

问题：{question}

请简明回答（不超过 5 句），并在每个结论后标注来源编号，编号只能来自上面资料。"""

# 2.3：1 个 few-shot（虚构示例），示范「结论后标 [n]、编号只来自资料」
_FEW_SHOT = [
    {
        "role": "user",
        "content": (
            "资料：\n[1] (d1#0) 预检请求使用 OPTIONS 方法发起。\n\n"
            "问题：预检请求用什么 HTTP 方法发起？\n\n"
            "请简明回答（不超过 5 句），并在每个结论后标注来源编号，编号只能来自上面资料。"
        ),
    },
    {
        "role": "assistant",
        "content": "预检请求使用 OPTIONS 方法发起[1]。",
    },
]


def _default_temperature() -> float:
    raw = get_env("LLM_TEMPERATURE", "0.2") or "0.2"
    try:
        return float(raw)
    except ValueError:
        return 0.2


class ChatClient:
    """硅基流动 OpenAI 兼容 chat 接口的最小封装。"""

    def __init__(self, base_url: str | None = None, model: str | None = None,
                 timeout: float = 60.0, feature: str = "generate",
                 http_client: httpx.Client | None = None):
        self._api_key = get_api_key()          # 本项目单平台单 key，复用兜底链
        self._base_url = (base_url or get_env(
            "LLM_BASE_URL", "https://api.siliconflow.cn/v1")).rstrip("/")
        self._model = model or get_env("LLM_MODEL", "deepseek-ai/DeepSeek-V3")
        self._feature = feature
        self._client = http_client or httpx.Client(timeout=timeout)

    def chat(self, messages: list[dict], **extra) -> str:
        payload = {"model": self._model, "messages": messages,
                   "temperature": extra.pop("temperature", _default_temperature()),
                   **extra}
        if "max_tokens" not in payload:
            default_max_tokens = get_env("LLM_MAX_TOKENS")
            if default_max_tokens:
                try:
                    payload["max_tokens"] = int(default_max_tokens)
                except ValueError:
                    log.warning("LLM_MAX_TOKENS=%r 不是整数，已忽略",
                                default_max_tokens)
        with trace_span(
            "llm.generate",
            kind="llm",
            component="kb-qa",
            input={"feature": self._feature, "model": self._model,
                   "temperature": payload.get("temperature"),
                   "messages": messages},
            attrs={"feature": self._feature, "model": self._model},
        ) as span:
            t0 = time.perf_counter()
            resp = self._client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=payload,
            )
            latency_ms = (time.perf_counter() - t0) * 1000
            if resp.status_code != 200:
                log_llm_call(self._feature, self._model, None, latency_ms,
                             ok=False, error=f"HTTP {resp.status_code}")
                msg = f"LLM 请求失败 {resp.status_code}: {resp.text[:200]}"
                span.fail(msg)
                span.attrs.update({"ok": False, "latency_ms": round(latency_ms, 1)})
                raise RuntimeError(msg)
            data = resp.json()
            choice = data["choices"][0]
            content = choice["message"]["content"]
            usage = data.get("usage") or {}
            log_llm_call(self._feature, self._model, data.get("usage"),
                         latency_ms, ok=True)
            if choice.get("finish_reason") == "length":
                log.warning("回答被 max_tokens 截断（finish_reason=length），可能不完整")
            span.output = {
                "content": content,
                "finish_reason": choice.get("finish_reason"),
                "latency_ms": round(latency_ms, 1),
            }
            span.attrs.update({
                "ok": True,
                "latency_ms": round(latency_ms, 1),
                "finish_reason": choice.get("finish_reason"),
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "total_tokens": int(usage.get("total_tokens") or 0),
            })
            return content


def build_context(hits: list[dict]) -> str:
    """把片段编号成 [1][2][3]，并带上来源定位。

    父块（PARENT_CHILD=1 入库时 child 的 meta 里带 parent_text）优先放父块原文：
    子块命中负责「准」，父块上下文负责「全」。
    """
    return "\n\n".join(
        f"[{i}] ({h['meta']['doc_id']}#{h['meta']['chunk_index']}) "
        f"{h['meta'].get('parent_text') or h['text']}"
        for i, h in enumerate(hits, start=1)
    )


def build_messages(question: str, hits: list[dict]) -> list[dict]:
    return [
        {"role": "system", "content": _system_prompt()},
        *_FEW_SHOT,
        {"role": "user", "content": _USER_TMPL.format(
            context=build_context(hits), question=question)},
    ]


def check_citations(answer: str, n_hits: int) -> list[int]:
    """返回越界引用编号；空列表表示全部合法。"""
    nums = {int(x) for x in re.findall(r"\[(\d+)\]", answer)}
    return sorted(n for n in nums if n < 1 or n > n_hits)


def extract_citations(answer: str, n_hits: int) -> list[int]:
    """返回答案里真正用到的合法编号（去重升序）。

    评测脚本读 citations 判断"答案有没有引用依据"；
    bad_citations 留给调试，看 LLM 编没编造编号。
    """
    nums = {int(x) for x in re.findall(r"\[(\d+)\]", answer)}
    return sorted(n for n in nums if 1 <= n <= n_hits)


def generate(question: str, hits: list[dict], llm: ChatClient | None = None) -> dict:
    """返回 {answer, citations, bad_citations}。

    citations     合法引用编号（评测脚本要这个字段）
    bad_citations 越界编号，便于调试 LLM 幻觉
    """
    if not hits:
        return {"answer": "资料中未提及", "citations": [], "bad_citations": []}
    llm = llm or ChatClient()
    answer = llm.chat(build_messages(question, hits))
    n = len(hits)
    return {
        "answer": answer,
        "citations": extract_citations(answer, n),
        "bad_citations": check_citations(answer, n),
    }
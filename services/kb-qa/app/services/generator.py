"""LLM 生成回答逻辑"""
"""generator: 检索片段 + 问题 → 带 [n] 引用的答案。"""
import re

import httpx

from app.config import get_api_key, get_env

_SYSTEM = (
    "你是企业知识库问答助手。只能依据用户提供的资料回答；"
    "资料中没有的信息，直接回答“资料中未提及”，不要编造。"
    "回答时必须在每个结论后用 [1] [2] 这样的编号标注依据。"
)

_USER_TMPL = """资料：
{context}

问题：{question}

请简明回答（不超过 5 句），并在每个结论后标注来源编号，编号只能来自上面资料。"""


class ChatClient:
    """硅基流动 OpenAI 兼容 chat 接口的最小封装。"""

    def __init__(self, base_url: str | None = None, model: str | None = None,
                 timeout: float = 60.0):
        self._api_key = get_api_key()          # 本项目单平台单 key，复用兜底链
        self._base_url = (base_url or get_env(
            "LLM_BASE_URL", "https://api.siliconflow.cn/v1")).rstrip("/")
        self._model = model or get_env("LLM_MODEL", "deepseek-ai/DeepSeek-V3")
        self._client = httpx.Client(timeout=timeout)

    def chat(self, messages: list[dict], **extra) -> str:
        resp = self._client.post(
            f"{self._base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={"model": self._model, "messages": messages,
                  "temperature": extra.pop("temperature", 0.2), **extra},
        )
        if resp.status_code != 200:
            raise RuntimeError(f"LLM 请求失败 {resp.status_code}: {resp.text[:200]}")
        return resp.json()["choices"][0]["message"]["content"]


def build_context(hits: list[dict]) -> str:
    """把片段编号成 [1][2][3]，并带上来源定位。"""
    return "\n\n".join(
        f"[{i}] ({h['meta']['doc_id']}#{h['meta']['chunk_index']}) {h['text']}"
        for i, h in enumerate(hits, start=1)
    )


def build_messages(question: str, hits: list[dict]) -> list[dict]:
    return [
        {"role": "system", "content": _SYSTEM},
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

"""LLM decision maker with strict JSON parsing and bounded retry."""
import asyncio
import json
import logging

import httpx

from .config import get_api_key, get_env

log = logging.getLogger(__name__)

MAX_DECIDE_RETRY = 2

DECIDE_SYSTEM = """你是一个 Agent 的决策器。根据目标和已执行的步骤，决定下一步。

你可以调用以下工具：
{tools}

必须只输出一个 JSON 对象，格式二选一：
{{"thought": "简短思考", "action": "tool", "tool": "工具名", "args": {{...}}}}
{{"thought": "简短思考", "action": "finish", "answer": "最终答案"}}

规则：
- 需要知识库内容时，先调 retrieve。
- 已有依据时用 finish，答案里用 hits 返回的 n 作为引用编号，如 [1]。
- 资料不足时直接 finish，回答“资料中没有提及”。
- 不许编造未在 observation 中出现的信息。
"""


class ChatClient:
    def __init__(self, base_url: str | None = None, model: str | None = None,
                 timeout: float = 60.0) -> None:
        self._api_key = get_api_key()
        self._base_url = (base_url or get_env(
            "AGENT_LLM_BASE_URL", "https://api.siliconflow.cn/v1")).rstrip("/")
        self._model = model or get_env(
            "AGENT_LLM_MODEL", "deepseek-ai/DeepSeek-V3")
        self._client = httpx.Client(timeout=timeout)

    def chat(self, messages: list[dict], **extra) -> str:
        resp = self._client.post(
            f"{self._base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={
                "model": self._model,
                "messages": messages,
                "temperature": extra.pop("temperature", 0.2),
                **extra,
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(f"LLM 请求失败 {resp.status_code}: {resp.text[:200]}")
        return resp.json()["choices"][0]["message"]["content"]


def _parse(text: str) -> dict | None:
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            return None
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict) or "action" not in data:
        return None
    return data


def _render_trace(trace: list[dict]) -> str:
    lines = []
    for item in trace:
        if item.get("type") != "step":
            continue
        lines.append(
            f'- step{item.get("step", "")}: {item.get("tool")}'
            f'({item.get("args")}) → {str(item.get("obs"))[:400]}'
        )
    return "\n".join(lines) or "（还没有执行任何步骤）"


def make_decide(client: ChatClient | None = None,
                max_retry: int = MAX_DECIDE_RETRY):
    chat_client = client or ChatClient()
    json_mode = get_env("LLM_JSON_MODE", "1") == "1"

    def _chat_once(prompt: str) -> str:
        extra = {"temperature": 0.0}
        if json_mode:
            extra["response_format"] = {"type": "json_object"}
        return chat_client.chat([{"role": "user", "content": prompt}], **extra)

    async def _decide(goal: str, tools: str, trace: list[dict]) -> dict:
        prompt = (
            DECIDE_SYSTEM.format(tools=tools)
            + f"\n\n目标：{goal}\n已执行步骤：\n{_render_trace(trace)}"
            + "\n\n请输出下一步 JSON："
        )
        for attempt in range(max_retry + 1):
            try:
                raw = await asyncio.to_thread(_chat_once, prompt)
            except Exception as exc:
                log.warning("decide 第 %s 次调用失败: %s", attempt + 1, exc)
                continue
            decision = _parse(raw)
            if decision:
                return decision
            preview = raw[:120] if isinstance(raw, str) else repr(raw)
            log.warning("decide 第 %s 次解析失败：%r", attempt + 1, preview)

        return {
            "thought": "决策解析失败，兜底拒答",
            "action": "finish",
            "answer": "资料中没有提及",
        }

    return _decide
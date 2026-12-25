"""LLM decision maker with strict JSON parsing and bounded retry.

第二章 2.1–2.3 / 2.5 / 2.6 / 2.8 的落点：
- ChatClient：超时、429/5xx/网络异常的重试 + 指数退避 + 抖动、usage / finish_reason /
  latency 采集、stream_chat 流式；
- Decision：决策 JSON 的 Pydantic 校验（action 只能是 tool/finish，字段缺失即失败）；
- make_decide：system / user 两条消息 + few-shot、重试时把上一次的非法输出带回去、
  finish_reason=length 按解析失败处理、按会话累计 token 做预算告警；
- _render_history：滑窗之外再加「更早消息摘要」和总字符上限。
"""
import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError, model_validator

from .config import get_api_key, get_env
from .observability import (
    get_session_id,
    get_trace_id,
    get_user_id,
    trace_span,
)

log = logging.getLogger(__name__)

MAX_DECIDE_RETRY = 2
MAX_HISTORY_MESSAGES = 8
MAX_HISTORY_ITEM_CHARS = 600
MAX_HISTORY_TOTAL_CHARS = 3000
MAX_CONTEXT_CHARS = 30000
HISTORY_SUMMARY_ITEM_CHARS = 80

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_BASE_DELAY = 0.5
RETRY_MAX_DELAY = 4.0
RETRY_JITTER = 0.25

DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V3"

# 2.6：会话 token 预算（进程内计数，重启就清空；生产应放 Redis）
_SESSION_TOKENS: dict[str, int] = {}
BUDGET_REFUSAL = "抱歉，本次会话的 token 预算已用完，请稍后再试。"

DECIDE_SYSTEM = """你是一个 Agent 的决策器。根据目标和已执行的步骤，决定下一步。

你可以调用以下工具：
{tools}

必须只输出一个 JSON 对象，格式二选一：
{{"thought": "简短思考", "action": "tool", "tool": "工具名", "args": {{...}}}}
{{"thought": "简短思考", "action": "finish", "answer": "最终答案"}}

规则：
- 需要知识库内容时，先调 retrieve；业务上下文指定了其他工具时也可以调用。
- 不要用完全相同的参数重复调用工具；对比类问题应分别用不同关键词检索各个概念。
- 已有依据时用 finish，知识型回答里用 hits 返回的 n 作为引用编号，如 [1]。
- 如果任务是知识问答且资料不足，直接 finish，回答“资料中没有提及”。
- 不许编造未在 observation 中出现的信息。
- 业务上下文中的角色和回答要求要遵守，但不要违反 JSON 输出格式。
"""

# 2.3：few-shot 教模型两种输出（tool 调用 / finish）。示例是虚构的，只用来固定格式。
FEW_SHOT: list[dict[str, str]] = [
    {
        "role": "user",
        "content": "示例（虚构）：用户问「Redis 有哪些数据类型？」，还没有执行任何步骤。请决定下一步。",
    },
    {
        "role": "assistant",
        "content": json.dumps(
            {
                "thought": "需要先检索知识库确认",
                "action": "tool",
                "tool": "retrieve",
                "args": {"question": "Redis 数据类型"},
            },
            ensure_ascii=False,
        ),
    },
    {
        "role": "user",
        "content": "示例（虚构）：上一步 retrieve 返回 hits，其中 [1] 列出了 Redis 的五种数据类型。请决定下一步。",
    },
    {
        "role": "assistant",
        "content": json.dumps(
            {
                "thought": "已有依据，可以作答",
                "action": "finish",
                "answer": "Redis 支持 String、List、Set、Hash、ZSet 五种数据类型[1]。",
            },
            ensure_ascii=False,
        ),
    },
]


@dataclass
class ChatResult:
    """一次 chat 调用的结果：正文 + usage + finish_reason + 耗时。"""

    content: str
    usage: dict | None = None
    finish_reason: str | None = None
    latency_ms: float = 0.0
    model: str = ""


class Decision(BaseModel):
    """决策 JSON 的 schema：action 只能是 tool / finish，字段缺失即校验失败。"""

    action: Literal["tool", "finish"]
    thought: str = ""
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    answer: str | None = None

    @model_validator(mode="after")
    def _check_required_fields(self) -> "Decision":
        if self.action == "tool" and not (self.tool or "").strip():
            raise ValueError("action=tool 时 tool 不能为空")
        if self.action == "finish" and not (self.answer or "").strip():
            raise ValueError("action=finish 时 answer 不能为空")
        return self


def _log_path() -> Path:
    raw = get_env("LLM_CALL_LOG")
    if raw:
        return Path(raw)
    # llm.py -> agent_runtime -> src -> agent_runtime(pkg) -> packages -> 仓库根
    return Path(__file__).resolve().parents[4] / "logs" / "llm_calls.jsonl"


def log_llm_call(feature: str, model: str | None, usage: dict | None,
                 latency_ms: float, *, ok: bool = True,
                 error: str | None = None) -> None:
    """2.6：每次 LLM 调用 append 一行 jsonl；写日志失败绝不影响主流程。"""
    try:
        usage = usage or {}
        record = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "feature": feature,
            "model": model,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "latency_ms": round(float(latency_ms), 1),
            "ok": bool(ok),
            "error": error,
            "trace_id": get_trace_id(),
            "session_id": get_session_id(),
            "user_id": get_user_id(),
        }
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - 日志失败不能拖垮调用
        log.warning("写 llm_calls.jsonl 失败", exc_info=True)


def _session_budget() -> int:
    raw = get_env("SESSION_TOKEN_BUDGET", "0") or "0"
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def session_over_budget(session_id: str) -> bool:
    budget = _session_budget()
    return budget > 0 and _SESSION_TOKENS.get(session_id, 0) >= budget


def record_session_tokens(session_id: str, tokens: int) -> int:
    total = _SESSION_TOKENS.get(session_id, 0) + int(tokens or 0)
    _SESSION_TOKENS[session_id] = total
    budget = _session_budget()
    if budget > 0 and total >= budget:
        log.warning("会话 %s token 已用 %s，超过预算 %s", session_id, total, budget)
    return total


def reset_session_budget() -> None:
    _SESSION_TOKENS.clear()


class ChatClient:
    def __init__(self, base_url: str | None = None, model: str | None = None,
                 timeout: float | httpx.Timeout | None = None,
                 max_retries: int = 2, feature: str = "unknown",
                 backoff_base: float = RETRY_BASE_DELAY,
                 http_client: httpx.Client | None = None) -> None:
        self._api_key = get_api_key()
        self._base_url = (base_url or get_env(
            "AGENT_LLM_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self._model = model or get_env("AGENT_LLM_MODEL", DEFAULT_MODEL)
        if timeout is None:
            timeout = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)
        elif isinstance(timeout, (int, float)):
            timeout = httpx.Timeout(timeout)
        self._timeout = timeout
        self._max_retries = max(0, int(max_retries))
        self._feature = feature
        self._backoff_base = backoff_base
        self._client = http_client or httpx.Client(timeout=timeout)

    def _backoff(self, attempt: int, reason: str) -> None:
        delay = min(RETRY_MAX_DELAY, self._backoff_base * (2 ** attempt))
        if self._backoff_base > 0:
            delay += random.uniform(0, RETRY_JITTER)
        log.warning("LLM 第 %s 次请求失败（%s），%.2fs 后重试",
                    attempt + 1, reason, delay)
        if delay > 0:
            time.sleep(delay)

    def _post(self, payload: dict) -> httpx.Response:
        """唯一网络出口：429/5xx/超时/网络异常重试，4xx 参数错不重试。"""
        url = f"{self._base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            last_attempt = attempt + 1 >= attempts
            try:
                resp = self._client.post(url, headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if last_attempt:
                    raise
                self._backoff(attempt, f"{type(exc).__name__}: {exc}")
                continue
            if resp.status_code == 200:
                return resp
            if resp.status_code in RETRYABLE_STATUS and not last_attempt:
                self._backoff(attempt, f"HTTP {resp.status_code}")
                continue
            raise RuntimeError(
                f"LLM 请求失败 {resp.status_code}: {resp.text[:200]}")
        raise RuntimeError("LLM 请求失败：重试次数用尽")  # pragma: no cover

    def chat_result(self, messages: list[dict], **extra) -> ChatResult:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": extra.pop("temperature", 0.2),
            **extra,
        }
        max_tokens = get_env("LLM_MAX_TOKENS")
        if max_tokens and "max_tokens" not in payload:
            try:
                payload["max_tokens"] = int(max_tokens)
            except ValueError:
                log.warning("LLM_MAX_TOKENS=%r 不是整数，已忽略", max_tokens)
        span_input = {
            "feature": self._feature,
            "model": self._model,
            "temperature": payload.get("temperature"),
            "messages": messages,
        }
        with trace_span(
            "llm.call",
            kind="llm",
            component="agent_runtime",
            input=span_input,
            attrs={"feature": self._feature, "model": self._model},
        ) as span:
            t0 = time.perf_counter()
            try:
                resp = self._post(payload)
                latency_ms = (time.perf_counter() - t0) * 1000
                data = resp.json()
                choice = data["choices"][0]
                result = ChatResult(
                    content=choice["message"]["content"],
                    usage=data.get("usage"),
                    finish_reason=choice.get("finish_reason"),
                    latency_ms=round(latency_ms, 1),
                    model=self._model,
                )
            except Exception as exc:
                latency_ms = (time.perf_counter() - t0) * 1000
                log_llm_call(self._feature, self._model, None, latency_ms,
                             ok=False, error=type(exc).__name__)
                span.fail(f"{type(exc).__name__}: {exc}")
                span.attrs.update({"ok": False, "latency_ms": round(latency_ms, 1)})
                raise
            log_llm_call(self._feature, self._model, result.usage,
                         result.latency_ms, ok=True)
            usage = result.usage or {}
            span.output = {
                "content": result.content,
                "finish_reason": result.finish_reason,
                "latency_ms": result.latency_ms,
            }
            span.attrs.update({
                "ok": True,
                "latency_ms": result.latency_ms,
                "finish_reason": result.finish_reason,
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "total_tokens": int(usage.get("total_tokens") or 0),
            })
            return result

    def chat(self, messages: list[dict], **extra) -> str:
        return self.chat_result(messages, **extra).content

    def stream_chat(self, messages: list[dict], **extra) -> Iterator[str]:
        """真流式：逐段 yield delta.content（OpenAI 兼容的 SSE 格式）。"""
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": extra.pop("temperature", 0.2),
            "stream": True,
            **extra,
        }
        url = f"{self._base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        with self._client.stream("POST", url, headers=headers,
                                 json=payload) as resp:
            if resp.status_code != 200:
                body = resp.read().decode("utf-8", errors="replace")[:200]
                raise RuntimeError(f"LLM 流式请求失败 {resp.status_code}: {body}")
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content")
                if piece:
                    yield piece

    def close(self) -> None:
        self._client.close()


def _parse(text: str) -> dict | None:
    """容错解析 + schema 校验：直接 JSON → 取首尾大括号再试 → Decision 校验。

    返回 Decision 里「实际给出过的字段」（exclude_unset），所以
    {"action": "finish", "answer": "ok"} 仍原样返回，旧测试与旧调用方都兼容。
    """
    if not text:
        return None
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(text[start:end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        try:
            return Decision.model_validate(data).model_dump(exclude_unset=True)
        except ValidationError:
            return None
    return None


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


def _history_items(history: list[dict] | None) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for item in history or []:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        items.append((str(item.get("role", "user")), content))
    return items


def _render_history(history: list[dict] | None) -> str:
    """2.5：滑窗（最后 8 条 × 单条 600 字）+ 更早消息摘要 + 总字符上限。"""
    items = _history_items(history)
    if not items:
        return "（无）"

    lines: list[str] = []
    budget = MAX_HISTORY_TOTAL_CHARS
    if len(items) > MAX_HISTORY_MESSAGES:
        earlier = items[:-MAX_HISTORY_MESSAGES]
        recent = items[-MAX_HISTORY_MESSAGES:]
        summary = " | ".join(
            f"{role}: {content[:HISTORY_SUMMARY_ITEM_CHARS]}"
            for role, content in earlier
        )
        summary_line = f"[更早对话摘要] {summary}（共 {len(earlier)} 条已省略）"
        max_summary = MAX_HISTORY_TOTAL_CHARS // 2
        if len(summary_line) > max_summary:
            summary_line = summary_line[:max_summary] + "…"
        lines.append(summary_line)
        budget -= len(summary_line) + 1
    else:
        recent = items

    recent_lines = [
        f"{role}: {content[:MAX_HISTORY_ITEM_CHARS]}" for role, content in recent
    ]
    kept: list[str] = []
    used = 0
    dropped = 0
    for idx in range(len(recent_lines) - 1, -1, -1):
        line = recent_lines[idx]
        cost = len(line) + 1
        if used + cost > budget:
            dropped = idx + 1
            break
        kept.append(line)
        used += cost
    kept.reverse()
    if dropped:
        kept.insert(0, f"（较早 {dropped} 条消息因超出字符上限已省略）")
    return "\n".join(lines + kept)


def _render_context(context: dict | None) -> str:
    if not context:
        return "（无）"
    try:
        text = json.dumps(context, ensure_ascii=False, indent=2, default=str)
    except TypeError:
        text = str(context)
    return text[:MAX_CONTEXT_CHARS]


def make_decide(client: ChatClient | None = None,
                max_retry: int = MAX_DECIDE_RETRY,
                session_id: str | None = None,
                few_shot: bool = True):
    chat_client = client or ChatClient(feature="decide")
    json_mode = get_env("LLM_JSON_MODE", "1") == "1"

    def _call(messages: list[dict]) -> ChatResult:
        extra: dict[str, Any] = {"temperature": 0.0}
        if json_mode:
            extra["response_format"] = {"type": "json_object"}
        if hasattr(chat_client, "chat_result"):
            return chat_client.chat_result(messages, **extra)
        # 兼容只实现了 chat() 的假客户端（老测试）
        return ChatResult(content=chat_client.chat(messages, **extra))

    async def _decide(goal: str, tools: str, trace: list[dict],
                      history: list[dict] | None = None,
                      context: dict | None = None) -> dict:
        if session_id and session_over_budget(session_id):
            log.warning("会话 %s 的 token 预算已用完（已用 %s），直接拒答",
                        session_id, _SESSION_TOKENS.get(session_id))
            return {"thought": "会话 token 预算超限",
                    "action": "finish", "answer": BUDGET_REFUSAL}

        user_content = (
            "业务上下文：\n" + _render_context(context)
            + "\n\n对话历史：\n" + _render_history(history)
            + f"\n\n当前问题：{goal}\n已执行步骤：\n{_render_trace(trace)}"
            + "\n\n业务上下文中若有角色、领域或回答要求，请在不违反 JSON 格式和引用规则的前提下遵守。"
            + "\n请输出下一步 JSON："
        )
        base_messages: list[dict] = [
            {"role": "system", "content": DECIDE_SYSTEM.format(tools=tools)}
        ]
        if few_shot:
            base_messages.extend(FEW_SHOT)
        base_messages.append({"role": "user", "content": user_content})

        last_raw: str | None = None
        for attempt in range(max_retry + 1):
            messages = list(base_messages)
            if last_raw is not None:
                preview = last_raw[:120].replace("\n", " ")
                messages.append({
                    "role": "user",
                    "content": (
                        f"上一次输出不是合法 JSON：{preview!r}。"
                        "请修正后只输出一个 JSON 对象，不要任何解释。"
                    ),
                })
            try:
                result = await asyncio.to_thread(_call, messages)
            except Exception as exc:
                log.warning("decide 第 %s 次调用失败: %s", attempt + 1, exc)
                continue
            if session_id:
                usage = result.usage or {}
                record_session_tokens(
                    session_id, int(usage.get("total_tokens") or 0))
            raw = result.content
            if result.finish_reason == "length":
                log.warning("decide 第 %s 次输出被 max_tokens 截断"
                            "（finish_reason=length），按解析失败处理", attempt + 1)
                last_raw = raw
                continue
            decision = _parse(raw)
            if decision:
                return decision
            last_raw = raw
            preview = raw[:120] if isinstance(raw, str) else repr(raw)
            log.warning("decide 第 %s 次解析失败：%r", attempt + 1, preview)

        return {
            "thought": "决策解析失败，兜底拒答",
            "action": "finish",
            "answer": "资料中没有提及。请补充相关资料或换一种问法后重试。",
        }

    return _decide
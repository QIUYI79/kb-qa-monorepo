"""Minimal Agent runtime: tool registry, decide/act loop, and trace."""
import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, ValidationError

from .errors import (
    MANUAL,
    NON_RETRYABLE,
    RETRYABLE,
    classify_error,
)
from .events import EventBus
from .observability import trace_span
from .security import redact_secrets

log = logging.getLogger(__name__)

MAX_OBS_CHARS = 4000
DEFAULT_TIMEOUT = 15.0


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable[..., Awaitable[Any]]
    args_model: type[BaseModel] | None = None


def _strip_titles(node: Any) -> Any:
    """去掉 model_json_schema() 自动带的 title 字段。

    取舍：title 只是给人类看的模型名，对模型填参没帮助，递归删掉省 token；
    type / properties / required / description / 约束字段全部保留。
    """
    if isinstance(node, dict):
        return {k: _strip_titles(v) for k, v in node.items() if k != "title"}
    if isinstance(node, list):
        return [_strip_titles(item) for item in node]
    return node


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"重复注册工具: {tool.name}")
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return list(self._tools)

    def schema_text(self) -> str:
        lines = []
        for t in self._tools.values():
            # 有 args_model 时 schema 由模型生成，和校验保持单一来源。
            schema = (
                _strip_titles(t.args_model.model_json_schema())
                if t.args_model is not None
                else t.schema
            )
            lines.append(
                f"- {t.name}: {t.description}\n  参数: "
                f"{json.dumps(schema, ensure_ascii=False)}"
            )
        return "\n".join(lines)

    async def call(self, name: str, args: dict,
                   timeout: float | None = None) -> str:
        if timeout is None:
            raw_timeout = (os.getenv("TOOL_TIMEOUT", "") or "").strip()
            if raw_timeout:
                try:
                    timeout = max(0.01, float(raw_timeout))
                except ValueError:
                    log.warning("TOOL_TIMEOUT=%r 不是数字，使用默认 %.1fs",
                                raw_timeout, DEFAULT_TIMEOUT)
                    timeout = DEFAULT_TIMEOUT
            else:
                timeout = DEFAULT_TIMEOUT
        with trace_span(
            f"tool.{name}",
            kind="tool",
            component="agent_runtime",
            input={"tool": name, "args": args},
            attrs={"tool": name},
        ) as span:
            def _fail(msg: str, category: str) -> str:
                span.attrs["error_category"] = category
                span.fail(msg)
                span.output = msg
                return msg

            tool = self._tools.get(name)
            if tool is None:
                msg = f"ERROR: 未知工具 {name}，可用: {self.names()} [{NON_RETRYABLE}]"
                return _fail(msg, NON_RETRYABLE)
            if not isinstance(args, dict):
                msg = (f"ERROR: 参数必须是 JSON 对象，收到 "
                       f"{type(args).__name__} [{NON_RETRYABLE}]")
                return _fail(msg, NON_RETRYABLE)
            if tool.args_model is not None:
                try:
                    args = tool.args_model.model_validate(args).model_dump()
                except ValidationError as exc:
                    first = exc.errors()[0]
                    loc = ".".join(str(part) for part in first.get("loc", ()))
                    prefix = f"{loc}: " if loc else ""
                    msg = (
                        f"ERROR: 参数校验失败: {prefix}{first.get('msg', '')} "
                        f"[{NON_RETRYABLE}]"
                    )
                    return _fail(msg, NON_RETRYABLE)
            try:
                result = await asyncio.wait_for(tool.fn(**args), timeout=timeout)
                obs = json.dumps(result, ensure_ascii=False, default=str)[:MAX_OBS_CHARS]
                span.attrs.update({"ok": True, "error_category": ""})
                span.output = obs
                return obs
            except asyncio.TimeoutError:
                msg = f"ERROR: 工具 {name} 超时({timeout}s) [{RETRYABLE}]"
                return _fail(msg, RETRYABLE)
            except Exception as exc:
                safe_exc = redact_secrets(exc)
                category = classify_error(exc)
                log.warning("工具 %s 执行失败 category=%s: %s",
                            name, category, safe_exc)
                msg = f"ERROR: 工具 {name} 失败: {safe_exc} [{category}]"
                span.attrs["exception_type"] = type(exc).__name__
                return _fail(msg, category)

    async def call_many(self, calls: list[tuple[str, dict]],
                        timeout: float | None = None) -> list[str]:
        """并发执行多个**互相独立**的工具调用，返回顺序与输入一致。

        有数据依赖的步骤必须继续串行；单个工具失败/超时只回填自己的
        ERROR 字符串，不会取消同批其他工具。每次 call 仍走同一套
        校验、超时和脱敏逻辑。
        """
        if not calls:
            return []
        with trace_span(
            "tool.batch",
            kind="tool",
            component="agent_runtime",
            input={"calls": [{"tool": name, "args": args}
                             for name, args in calls]},
            attrs={"n_calls": len(calls)},
        ) as span:
            results = await asyncio.gather(*(
                self.call(name, args, timeout=timeout)
                for name, args in calls
            ))
            ok_flags = [not str(r).startswith("ERROR:") for r in results]
            span.output = {
                "ok": ok_flags,
                "results": [str(r)[:200] for r in results],
            }
            span.attrs.update({
                "ok": all(ok_flags),
                "ok_count": sum(ok_flags),
                "error_count": len(ok_flags) - sum(ok_flags),
            })
            return list(results)


@dataclass
class AgentState:
    goal: str
    context: dict[str, Any] = field(default_factory=dict)
    history: list[dict[str, str]] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    step: int = 0
    max_steps: int = 6
    finished: bool = False
    refused: bool = False
    answer: str = ""
    stop_reason: str = ""


class AgentRuntime:
    def __init__(self, decide_fn: Callable[..., Awaitable[dict]],
                 registry: ToolRegistry, *, max_same_action: int = 3,
                 event_bus: EventBus | None = None) -> None:
        self._decide = decide_fn
        self.registry = registry
        # 4.3：连续相同 (tool, args) 达到该次数即判定无进展，提前退出。
        self.max_same_action = max(2, int(max_same_action))
        self.event_bus = event_bus

    def _emit(self, event_type: str, data: dict, *, step: int = 0) -> None:
        if self.event_bus is not None:
            self.event_bus.publish(event_type, data, step=step)

    async def run(self, state: AgentState) -> AgentState:
        same_counts: dict[str, int] = {}
        while not state.finished and state.step < state.max_steps:
            state.step += 1
            self._emit("thinking", {"stage": "decide"}, step=state.step)
            try:
                decision = await self._decide(
                    goal=state.goal,
                    tools=self.registry.schema_text(),
                    trace=state.trace,
                    context=state.context,
                    history=state.history,
                )
            except Exception as exc:
                safe_exc = redact_secrets(exc)
                log.exception("decide 执行失败")
                category = classify_error(exc)
                state.answer = "抱歉，本次决策失败，未能得到可靠依据。请稍后重试，或补充资料后换一种问法。"
                state.refused = True
                state.stop_reason = "decide_error"
                state.trace.append({
                    "type": "error",
                    "step": state.step,
                    "error_category": category,
                    "obs": f"ERROR: decide 失败: {safe_exc} [{category}]",
                })
                self._emit(
                    "error",
                    {"stage": "decide", "message": f"decide 失败: {safe_exc}"},
                    step=state.step,
                )
                break
            if not isinstance(decision, dict):
                decision = {}

            action = decision.get("action")
            if action == "finish":
                state.answer = decision.get("answer", "")
                state.finished = True
                state.stop_reason = "finished"
                state.trace.append({"type": "finish",
                                    "thought": decision.get("thought", "")})
                break

            if action == "tool":
                tool_name = decision.get("tool")
                args = decision.get("args") or {}
                fingerprint = json.dumps(
                    [tool_name, args], ensure_ascii=False,
                    sort_keys=True, default=str,
                )
                same_counts[fingerprint] = same_counts.get(fingerprint, 0) + 1
                if not tool_name:
                    obs = f"ERROR: action=tool 但缺少 tool 字段 [{NON_RETRYABLE}]"
                    self._emit(
                        "error", {"stage": "tool", "message": obs},
                        step=state.step,
                    )
                else:
                    self._emit(
                        "tool_call",
                        {
                            "tool": tool_name,
                            "args": args,
                            "thought": decision.get("thought", ""),
                        },
                        step=state.step,
                    )
                    obs = await self.registry.call(tool_name, args)
                    self._emit(
                        "tool_result",
                        {
                            "tool": tool_name,
                            "ok": not str(obs).startswith("ERROR:"),
                            "obs": str(obs)[:1000],
                        },
                        step=state.step,
                    )
                state.trace.append({
                    "type": "step",
                    "step": state.step,
                    "thought": decision.get("thought", ""),
                    "tool": tool_name,
                    "args": args,
                    "obs": obs,
                })
                if same_counts[fingerprint] >= self.max_same_action:
                    state.refused = True
                    state.stop_reason = "no_progress"
                    state.answer = (
                        "抱歉，连续多次重复相同的工具调用且没有新进展，"
                        "未能得到可靠依据。请补充相关资料、换一种问法，或稍后重试。"
                    )
                    state.trace.append({
                        "type": "no_progress",
                        "step": state.step,
                        "tool": tool_name,
                        "args": args,
                    })
                    self._emit(
                        "error",
                        {"stage": "no_progress", "message": "连续重复相同工具调用"},
                        step=state.step,
                    )
                    break
                continue

            obs = f"ERROR: 未知 action {action!r}，只能是 'tool' 或 'finish' [{NON_RETRYABLE}]"
            self._emit(
                "error", {"stage": "decision", "message": obs},
                step=state.step,
            )
            state.trace.append({
                "type": "step",
                "step": state.step,
                "thought": decision.get("thought", ""),
                "tool": None,
                "args": {},
                "obs": obs,
            })

        if not state.finished and not state.refused:
            state.stop_reason = "max_steps"
        if not state.finished:
            state.answer = state.answer or "抱歉，本次检索未能得到可靠依据。请补充相关资料、换一种问法，或稍后重试。"
            state.refused = True
        return state
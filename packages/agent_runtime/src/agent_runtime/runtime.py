"""Minimal Agent runtime: tool registry, decide/act loop, and trace."""
import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, ValidationError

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
                   timeout: float = DEFAULT_TIMEOUT) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return f"ERROR: 未知工具 {name}，可用: {self.names()}"
        if tool.args_model is not None:
            try:
                args = tool.args_model.model_validate(args).model_dump()
            except ValidationError as exc:
                first = exc.errors()[0]
                loc = ".".join(str(part) for part in first.get("loc", ()))
                prefix = f"{loc}: " if loc else ""
                return f"ERROR: 参数校验失败: {prefix}{first.get('msg', '')}"
        try:
            result = await asyncio.wait_for(tool.fn(**args), timeout=timeout)
            return json.dumps(result, ensure_ascii=False, default=str)[:MAX_OBS_CHARS]
        except asyncio.TimeoutError:
            return f"ERROR: 工具 {name} 超时({timeout}s)"
        except Exception as exc:
            log.exception("工具 %s 执行失败", name)
            return f"ERROR: 工具 {name} 失败: {exc}"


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


class AgentRuntime:
    def __init__(self, decide_fn: Callable[..., Awaitable[dict]],
                 registry: ToolRegistry) -> None:
        self._decide = decide_fn
        self.registry = registry

    async def run(self, state: AgentState) -> AgentState:
        while not state.finished and state.step < state.max_steps:
            state.step += 1
            try:
                decision = await self._decide(
                    goal=state.goal,
                    tools=self.registry.schema_text(),
                    trace=state.trace,
                    context=state.context,
                    history=state.history,
                )
            except Exception as exc:
                log.exception("decide 执行失败")
                state.answer = "抱歉，本次决策失败，未能得到可靠依据。"
                state.refused = True
                state.trace.append({
                    "type": "error",
                    "step": state.step,
                    "obs": f"ERROR: decide 失败: {exc}",
                })
                break
            if not isinstance(decision, dict):
                decision = {}

            action = decision.get("action")
            if action == "finish":
                state.answer = decision.get("answer", "")
                state.finished = True
                state.trace.append({"type": "finish",
                                    "thought": decision.get("thought", "")})
                break

            if action == "tool":
                tool_name = decision.get("tool")
                args = decision.get("args") or {}
                if not tool_name:
                    obs = "ERROR: action=tool 但缺少 tool 字段"
                else:
                    obs = await self.registry.call(tool_name, args)
                state.trace.append({
                    "type": "step",
                    "step": state.step,
                    "thought": decision.get("thought", ""),
                    "tool": tool_name,
                    "args": args,
                    "obs": obs,
                })
                continue

            obs = f"ERROR: 未知 action {action!r}，只能是 'tool' 或 'finish'"
            state.trace.append({
                "type": "step",
                "step": state.step,
                "thought": decision.get("thought", ""),
                "tool": None,
                "args": {},
                "obs": obs,
            })

        if not state.finished:
            state.answer = "抱歉，本次检索未能得到可靠依据。"
            state.refused = True
        return state
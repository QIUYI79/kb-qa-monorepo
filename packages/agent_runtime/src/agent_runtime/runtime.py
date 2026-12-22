"""Minimal Agent runtime: tool registry, decide/act loop, and trace."""
import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

log = logging.getLogger(__name__)

MAX_OBS_CHARS = 4000
DEFAULT_TIMEOUT = 15.0


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    fn: Callable[..., Awaitable[Any]]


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
        return "\n".join(
            f"- {t.name}: {t.description}\n  参数: "
            f"{json.dumps(t.schema, ensure_ascii=False)}"
            for t in self._tools.values()
        )

    async def call(self, name: str, args: dict,
                   timeout: float = DEFAULT_TIMEOUT) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return f"ERROR: 未知工具 {name}，可用: {self.names()}"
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
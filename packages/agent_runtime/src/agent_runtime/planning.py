"""4.3 Plan-and-Execute：先规划步骤，再逐步执行，失败可重规划。

与 ReAct（AgentRuntime 的 decide-act 循环）的区别：
- ReAct：每一步都调用一次 LLM 重新决定下一步，边想边做，灵活但调用次数多；
- Plan-and-Execute：先一次性生成步骤清单，再按清单执行；每步只关心当前子任务，
  执行失败时才触发一次重规划。步骤可并行/可回放，但计划可能过时。
"""
import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .runtime import AgentRuntime, AgentState, ToolRegistry


@dataclass
class PlanResult:
    answer: str
    plan: list[str] = field(default_factory=list)
    step_results: list[dict] = field(default_factory=list)
    replans: int = 0
    refused: bool = False
    trace: list[dict] = field(default_factory=list)


def parse_plan(raw: Any, max_steps: int = 6) -> list[str]:
    """把 LLM 返回的计划解析成步骤列表，容错 JSON 数组 / 编号行 / 纯文本行。"""
    if isinstance(raw, list):
        steps = [str(x).strip() for x in raw]
    else:
        text = str(raw or "").strip()
        steps = []
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            steps = [str(x).strip() for x in data]
        elif isinstance(data, dict) and isinstance(data.get("steps"), list):
            steps = [str(x).strip() for x in data["steps"]]
        else:
            for line in text.splitlines():
                line = line.strip().lstrip("-·• ").strip()
                # 去掉 "1. " / "1) " / "1、" 前缀
                for sep in (". ", ") ", "、", "．"):
                    head, found, tail = line.partition(sep)
                    if found and head.isdigit():
                        line = tail.strip()
                        break
                if line:
                    steps.append(line)
    steps = [s for s in steps if s]
    return steps[:max_steps]


async def run_plan_and_execute(
    goal: str,
    plan_fn: Callable[[str], Awaitable[Any]],
    decide_fn: Callable[..., Awaitable[dict]],
    registry: ToolRegistry,
    *,
    max_steps: int = 6,
    max_sub_steps: int = 4,
    max_replans: int = 1,
) -> PlanResult:
    """先让 plan_fn 生成计划，再逐步用 AgentRuntime 执行每个子任务。

    - 每步子任务走一个独立的小 AgentState（max_steps=max_sub_steps）；
    - 某步拒绝/失败：若还可重规划，把失败信息交回 plan_fn 重新出剩余计划；
      否则整体拒答（不拼凑未完成的结果）。
    """
    if not goal or not goal.strip():
        raise ValueError("goal 不能为空")

    result = PlanResult(answer="")
    remaining = parse_plan(await plan_fn(goal), max_steps=max_steps)
    if not remaining:
        result.refused = True
        result.answer = "抱歉，未能生成可执行的计划。"
        result.trace.append({"type": "plan", "error": "empty_plan"})
        return result
    result.plan = list(remaining)
    result.trace.append({"type": "plan", "steps": list(remaining)})

    replans = 0
    idx = 0
    while idx < len(remaining):
        step = remaining[idx]
        state = await AgentRuntime(decide_fn, registry).run(
            AgentState(
                goal=f"{goal}\n当前子任务：{step}",
                max_steps=max_sub_steps,
            )
        )
        ok = state.finished and not state.refused and bool(state.answer)
        result.step_results.append({
            "step": step,
            "ok": ok,
            "answer": state.answer,
            "stop_reason": state.stop_reason,
        })
        result.trace.append({
            "type": "step",
            "index": idx,
            "step": step,
            "ok": ok,
            "stop_reason": state.stop_reason,
            "answer": state.answer,
        })
        if ok:
            result.answer = state.answer
            idx += 1
            continue

        if replans >= max_replans:
            result.refused = True
            result.answer = "抱歉，计划执行失败且无法继续重规划，未能得到可靠结果。"
            return result
        replans += 1
        result.replans = replans
        feedback = (
            f"{goal}\n已完成的步骤：{result.step_results[:-1]}\n"
            f"执行失败的步骤：{step}（原因：{state.answer or state.stop_reason}）\n"
            f"请重新规划剩余步骤，只输出 JSON 字符串数组。"
        )
        new_plan = parse_plan(
            await plan_fn(feedback),
            max_steps=max_steps - idx,
        )
        result.trace.append({"type": "replan", "steps": new_plan})
        if not new_plan:
            result.refused = True
            result.answer = "抱歉，重规划没有得到新步骤，未能得到可靠结果。"
            return result
        result.plan.extend(new_plan)
        remaining = remaining[:idx] + new_plan

    if not result.answer:
        result.refused = True
        result.answer = "抱歉，未能完成计划中的任何步骤。"
    return result
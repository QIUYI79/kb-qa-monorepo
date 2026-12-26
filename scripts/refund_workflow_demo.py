"""第十二章：RefundWorkflow 独立演示脚本（不接入主链路，不是电商退款产品）。

演示内容：
1. happy_path：槽位填充（选订单 -> 填原因 -> 确认）到 done；
2. cancel_terminal：用户取消进入 cancelled 终态，再输入不会回退、不触发退款；
3. empty_orders：上游 list_orders 没有可退订单时进入 cancelled；
4. idempotency：退款失败后重试复用同一幂等键，成功后同键重放不再调用下游。

运行：
    .venv\\Scripts\\python.exe scripts/refund_workflow_demo.py
    .venv\\Scripts\\python.exe scripts/refund_workflow_demo.py --scenario idempotency --json
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable

from agent_runtime.workflow import TERMINAL_STATES, RefundWorkflow

ORDERS: list[dict[str, Any]] = [
    {"order_id": "ORD-DEMO-001", "title": "演示商品 A", "price": 5999, "status": "可退"},
    {"order_id": "ORD-DEMO-002", "title": "演示商品 B", "price": 299, "status": "可退"},
    {"order_id": "ORD-DEMO-003", "title": "演示商品 C", "price": 39, "status": "可退"},
]


def _make_workflow(
    *,
    orders: list[dict[str, Any]] | None = None,
    refund_factory: Callable[[list[Any]], Callable[..., dict]] | None = None,
) -> tuple[RefundWorkflow, list[Any]]:
    calls: list[Any] = []
    source = ORDERS if orders is None else orders

    if refund_factory is None:
        def refund(order_id: str, reason: str, idempotency_key: str | None = None) -> dict:
            calls.append(idempotency_key)
            return {"ok": True, "refund_id": f"R-{len(calls)}"}
    else:
        refund = refund_factory(calls)

    wf = RefundWorkflow(list_orders=lambda: list(source), refund=refund)
    return wf, calls


def _scenario_happy_path() -> dict[str, Any]:
    wf, calls = _make_workflow()
    states = [wf.state]
    actions: list[str] = []
    for text in ("我要退款", "第 2 笔", "买错了", "确认"):
        reply = wf.handle(text)
        states.append(reply.state)
        actions.append(reply.action)
    return {
        "states": states,
        "actions": actions,
        "final_state": wf.state,
        "downstream_calls": len(calls),
        "idempotency_key": wf.slots.get("idempotency_key"),
        "transition_history": wf.history,
    }


def _scenario_cancel_terminal() -> dict[str, Any]:
    wf, calls = _make_workflow()
    for text in ("我要退款", "1", "不想要了", "取消"):
        wf.handle(text)
    after_terminal = wf.handle("确认")
    return {
        "final_state": wf.state,
        "is_terminal": wf.state in TERMINAL_STATES,
        "terminal_input_state": after_terminal.state,
        "terminal_input_action": after_terminal.action,
        "terminal_blocked": (
            after_terminal.state == "cancelled"
            and after_terminal.action == "cancel"
            and "不能回退" in after_terminal.prompt
        ),
        "downstream_calls": len(calls),
    }


def _scenario_empty_orders() -> dict[str, Any]:
    wf, calls = _make_workflow(orders=[])
    first = wf.handle("我要退款")
    after_terminal = wf.handle("确认")
    return {
        "first_state": first.state,
        "first_action": first.action,
        "no_refundable_orders": "没有可退订单" in first.prompt,
        "final_state": wf.state,
        "terminal_blocked": (
            after_terminal.state == "cancelled"
            and after_terminal.action == "cancel"
            and "不能回退" in after_terminal.prompt
        ),
        "downstream_calls": len(calls),
        "transition_history": wf.history,
    }


def _scenario_idempotency() -> dict[str, Any]:
    def flaky_factory(calls: list[Any]) -> Callable[..., dict]:
        def flaky(order_id: str, reason: str, idempotency_key: str | None = None) -> dict:
            calls.append(idempotency_key)
            if len(calls) == 1:
                raise TimeoutError("downstream timeout (may have executed)")
            return {"ok": True, "refund_id": "R-ok"}

        return flaky

    wf, calls = _make_workflow(refund_factory=flaky_factory)
    wf.handle("我要退款")
    wf.handle("1")
    wf.handle("坏了")
    first_attempt = wf.handle("确认")
    key = wf.slots.get("idempotency_key")
    retry = wf.handle("确认")
    replay = wf.refund("ORD-DEMO-001", "坏了", idempotency_key=key)
    return {
        "first_attempt_state": first_attempt.state,
        "first_attempt_action": first_attempt.action,
        "final_state": retry.state,
        "final_action": retry.action,
        "idempotency_key": key,
        "downstream_calls": len(calls),
        "same_key_on_retry": len(calls) == 2 and calls[0] == calls[1] == key,
        "replay_reused": len(calls) == 2 and replay == {"ok": True, "refund_id": "R-ok"},
        "replay_result": replay,
    }


SCENARIOS: dict[str, Callable[[], dict[str, Any]]] = {
    "happy_path": _scenario_happy_path,
    "cancel_terminal": _scenario_cancel_terminal,
    "empty_orders": _scenario_empty_orders,
    "idempotency": _scenario_idempotency,
}


def _ensure_utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=(*SCENARIOS.keys(), "all"),
        default="all",
        help="要演示的场景；默认 all",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    results = {name: SCENARIOS[name]() for name in names}

    if args.json:
        payload: Any = results if len(names) > 1 else results[names[0]]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    for name in names:
        print(f"[{name}]")
        for key, value in results[name].items():
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            print(f"{key}={value}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
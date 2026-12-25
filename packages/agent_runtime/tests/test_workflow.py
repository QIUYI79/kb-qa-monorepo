import pytest

from agent_runtime.workflow import (
    InvalidTransition,
    RefundWorkflow,
    TERMINAL_STATES,
)


ORDERS = [
    {"order_id": "ORD-001", "title": "iPhone 15", "price": 5999, "status": "已发货"},
    {"order_id": "ORD-002", "title": "耳机", "price": 299, "status": "已完成"},
    {"order_id": "ORD-003", "title": "手机壳", "price": 39, "status": "已完成"},
]


def _workflow(calls=None):
    calls = calls if calls is not None else []

    def refund(order_id, reason):
        calls.append((order_id, reason))
        return {"ok": True}

    return RefundWorkflow(list_orders=lambda: list(ORDERS), refund=refund), calls


def test_missing_order_slot_asks_user_to_pick_from_list():
    wf, _ = _workflow()
    reply = wf.handle("我要退款")
    assert reply.state == "awaiting_order"
    assert reply.action == "ask"
    assert "3 笔可退订单" in reply.prompt
    assert "iPhone 15" in reply.prompt and "耳机" in reply.prompt
    assert reply.slots["order_id"] is None


def test_slot_filling_happy_path_executes_refund_once():
    calls = []
    wf, _ = _workflow(calls)
    wf.handle("我要退款")
    reply = wf.handle("第 2 笔")
    assert reply.state == "awaiting_reason"
    assert reply.slots["order_id"] == "ORD-002"
    reply = wf.handle("买错了")
    assert reply.state == "awaiting_confirm"
    assert reply.slots["reason"] == "买错了"
    assert "耳机" in reply.prompt and "299" in reply.prompt
    reply = wf.handle("确认")
    assert reply.state == "done"
    assert reply.action == "done"
    assert calls == [("ORD-002", "买错了")]
    assert reply.slots["confirmed"] is True


def test_invalid_order_choice_keeps_asking():
    wf, _ = _workflow()
    wf.handle("我要退款")
    reply = wf.handle("第 9 笔")
    assert reply.state == "awaiting_order"
    assert "没识别到" in reply.prompt
    reply = wf.handle("ORD-003")
    assert reply.state == "awaiting_reason"
    assert reply.slots["order_id"] == "ORD-003"


def test_cancel_and_terminal_state_cannot_roll_back():
    calls = []
    wf, _ = _workflow(calls)
    wf.handle("我要退款")
    wf.handle("1")
    wf.handle("不想要了")
    assert wf.handle("取消").state == "cancelled"
    assert wf.state in TERMINAL_STATES
    # 终态后再输入任何东西都不回退、不触发退款
    again = wf.handle("确认")
    assert again.state == "cancelled"
    assert again.action == "cancel"
    assert "不能回退" in again.prompt
    assert calls == []
    with pytest.raises(InvalidTransition):
        wf._to("processing")


def test_done_terminal_state_rejects_new_input():
    wf, calls = _workflow()
    wf.handle("退款")
    wf.handle("ORD-001")
    wf.handle("重复下单")
    wf.handle("确认")
    assert wf.state == "done"
    again = wf.handle("再退一次")
    assert again.state == "done"
    assert "不能回退" in again.prompt
    assert len(calls) == 1


def test_refund_failure_returns_to_confirm_state():
    attempts = {"n": 0}

    def flaky_refund(order_id, reason):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("下游超时")
        return {"ok": True}

    wf = RefundWorkflow(list_orders=lambda: list(ORDERS), refund=flaky_refund)
    wf.handle("退款")
    wf.handle("1")
    wf.handle("原因")
    reply = wf.handle("确认")
    assert reply.action == "error"
    assert reply.state == "awaiting_confirm"
    reply = wf.handle("确认")
    assert reply.state == "done"
    assert attempts["n"] == 2


def test_snapshot_and_restore_mid_flow():
    wf, _ = _workflow()
    wf.handle("退款")
    wf.handle("3")
    snap = wf.snapshot()
    restored = RefundWorkflow.from_snapshot(
        snap, list_orders=lambda: list(ORDERS),
        refund=lambda oid, reason: {"ok": True},
    )
    assert restored.state == "awaiting_reason"
    assert restored.slots["order_id"] == "ORD-003"
    assert restored.handle("不想要了").state == "awaiting_confirm"


def test_refund_idempotency_key_returns_first_result_and_different_key_runs():
    calls = []

    def refund(order_id, reason, idempotency_key=None):
        calls.append((order_id, reason, idempotency_key))
        return {"ok": True, "refund_id": f"R-{len(calls)}"}

    wf = RefundWorkflow(list_orders=lambda: list(ORDERS), refund=refund)
    first = wf.refund("ORD-001", "坏了", idempotency_key="k1")
    second = wf.refund("ORD-001", "坏了", idempotency_key="k1")
    third = wf.refund("ORD-001", "坏了", idempotency_key="k2")

    assert first == second == {"ok": True, "refund_id": "R-1"}
    assert third == {"ok": True, "refund_id": "R-2"}
    assert [c[2] for c in calls] == ["k1", "k2"]


def test_refund_timeout_retry_uses_same_key_and_success_is_not_repeated():
    calls = []

    def refund(order_id, reason, idempotency_key=None):
        calls.append(idempotency_key)
        if len(calls) == 1:
            raise TimeoutError("下游超时，但可能已执行")
        return {"ok": True, "refund_id": "R-ok"}

    wf = RefundWorkflow(list_orders=lambda: list(ORDERS), refund=refund)
    wf.handle("退款")
    wf.handle("1")
    wf.handle("原因")
    first = wf.handle("确认")
    assert first.action == "error" and first.state == "awaiting_confirm"
    key = wf.slots["idempotency_key"]
    second = wf.handle("确认")
    assert second.state == "done"
    assert len(calls) == 2 and calls[0] == calls[1] == key
    # 已成功后再用同一个 key 重试，直接命中缓存，不再调用下游
    again = wf.refund("ORD-001", "原因", idempotency_key=key)
    assert again == {"ok": True, "refund_id": "R-ok"}
    assert len(calls) == 2


def test_idempotency_results_survive_snapshot_restore():
    calls = []

    def refund(order_id, reason, idempotency_key=None):
        calls.append(idempotency_key)
        return {"ok": True, "refund_id": "R-1"}

    wf = RefundWorkflow(list_orders=lambda: list(ORDERS), refund=refund)
    wf.refund("ORD-001", "坏了", idempotency_key="k-snap")
    restored = RefundWorkflow.from_snapshot(
        wf.snapshot(),
        list_orders=lambda: list(ORDERS),
        refund=refund,
    )
    assert restored.refund("ORD-001", "坏了", idempotency_key="k-snap") == {
        "ok": True, "refund_id": "R-1",
    }
    assert calls == ["k-snap"]
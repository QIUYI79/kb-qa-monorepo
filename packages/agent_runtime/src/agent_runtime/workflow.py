"""4.5 状态机 / 槽位填充：退款流程示例。

状态图（Mermaid）：
    stateDiagram-v2
        [*] --> idle
        idle --> awaiting_order: 用户说「我要退款」
        awaiting_order --> awaiting_reason: 用户选定订单（填 order_id 槽位）
        awaiting_reason --> awaiting_confirm: 用户说明原因（填 reason 槽位）
        awaiting_confirm --> processing: 用户确认
        awaiting_confirm --> cancelled: 用户取消
        processing --> done: 退款接口成功
        processing --> awaiting_confirm: 退款接口失败（可重试/取消）
        done --> [*]
        cancelled --> [*]

终态 done / cancelled 不可回退到之前的任何状态。
"""
import inspect
from dataclasses import dataclass, field
from typing import Any, Callable


class InvalidTransition(RuntimeError):
    """非法状态迁移（例如从终态回退）。"""


@dataclass
class WorkflowReply:
    state: str
    action: str  # ask | confirm | done | cancel | error
    prompt: str
    slots: dict[str, Any] = field(default_factory=dict)
    order: dict[str, Any] | None = None


_ALLOWED: dict[str, set[str]] = {
    "idle": {"awaiting_order", "cancelled"},
    "awaiting_order": {"awaiting_order", "awaiting_reason", "cancelled"},
    "awaiting_reason": {"awaiting_reason", "awaiting_confirm", "cancelled"},
    "awaiting_confirm": {
        "awaiting_confirm", "processing", "cancelled",
    },
    "processing": {"done", "awaiting_confirm", "cancelled"},
    "done": set(),
    "cancelled": set(),
}
TERMINAL_STATES = frozenset({"done", "cancelled"})
_YES = ("确认", "确定", "是的", "是", "好的", "可以", "yes", "y")
_NO = ("取消", "不退了", "算了", "否", "不", "no", "n")
_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5}


@dataclass(init=False)
class RefundWorkflow:
    """退款槽位填充状态机。

    list_orders: 无参数，返回当前用户可退订单列表（每项含 order_id/title/price/status）。
    refund: 可选，执行退款；测试可注入假函数记录调用。支持
        refund(order_id, reason) 或 refund(order_id, reason, idempotency_key=...)。
    """

    list_orders: Callable[[], list[dict]]
    state: str = "idle"
    slots: dict[str, Any] = field(default_factory=lambda: {
        "order_id": None,
        "reason": None,
        "confirmed": False,
    })
    orders: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    idempotency_results: dict[str, dict] = field(default_factory=dict)

    def __init__(self, list_orders: Callable[[], list[dict]],
                 refund: Callable[..., dict] | None = None,
                 state: str = "idle",
                 slots: dict[str, Any] | None = None,
                 orders: list[dict] | None = None,
                 history: list[dict] | None = None,
                 idempotency_results: dict[str, dict] | None = None) -> None:
        self.list_orders = list_orders
        self._refund_impl = refund
        self.state = state
        self.slots = dict(slots) if slots is not None else {
            "order_id": None,
            "reason": None,
            "confirmed": False,
        }
        self.orders = list(orders or [])
        self.history = list(history or [])
        self.idempotency_results = dict(idempotency_results or {})

    def refund(self, order_id: str, reason: str,
               idempotency_key: str | None = None) -> dict:
        """幂等执行退款：同 key 直接返回首次结果，不重复调用下游。"""
        key = (idempotency_key or "").strip()
        if key and key in self.idempotency_results:
            return dict(self.idempotency_results[key])
        impl = self._refund_impl
        if impl is None:
            result: dict = {"ok": True}
        else:
            params = None
            try:
                params = inspect.signature(impl).parameters
            except (TypeError, ValueError):
                params = None
            accepts_key = params is not None and (
                "idempotency_key" in params
                or any(p.kind == inspect.Parameter.VAR_KEYWORD
                       for p in params.values())
            )
            if accepts_key:
                result = impl(order_id, reason, idempotency_key=key)
            else:
                result = impl(order_id, reason)
            if not isinstance(result, dict):
                result = {"ok": True, "result": result}
        if key:
            self.idempotency_results[key] = dict(result)
        return dict(result)

    # ---------- 状态迁移 ----------
    def can_transition(self, target: str) -> bool:
        return target in _ALLOWED.get(self.state, set())

    def _to(self, target: str) -> None:
        if not self.can_transition(target):
            raise InvalidTransition(
                f"不允许从 {self.state} 迁移到 {target}"
            )
        self.history.append({"from": self.state, "to": target})
        self.state = target

    def snapshot(self) -> dict:
        return {
            "state": self.state,
            "slots": dict(self.slots),
            "orders": list(self.orders),
            "history": list(self.history),
            "idempotency_results": dict(self.idempotency_results),
        }

    @classmethod
    def from_snapshot(cls, data: dict, *,
                      list_orders: Callable[[], list[dict]],
                      refund: Callable[..., dict] | None = None
                      ) -> "RefundWorkflow":
        return cls(
            list_orders=list_orders,
            refund=refund,
            state=data.get("state", "idle"),
            slots=dict(data.get("slots") or {}),
            orders=list(data.get("orders") or []),
            history=list(data.get("history") or []),
            idempotency_results=dict(data.get("idempotency_results") or {}),
        )

    # ---------- 工具 ----------
    @staticmethod
    def _fmt_order(index: int, order: dict) -> str:
        return (
            f"{index}. {order.get('title', '未知商品')}，"
            f"¥{order.get('price', '?')}，{order.get('status', '')}"
        )

    def _order_prompt(self) -> str:
        lines = [
            f"{i}. {self._fmt_order(i, o).split('. ', 1)[-1]}"
            for i, o in enumerate(self.orders, start=1)
        ]
        return (
            f"您最近有 {len(self.orders)} 笔可退订单：\n"
            + "\n".join(lines)
            + "\n请问要退哪一笔？"
        )

    def _parse_order_choice(self, text: str) -> dict | None:
        raw = (text or "").strip()
        if not raw:
            return None
        # 直接给出 order_id
        for order in self.orders:
            oid = str(order.get("order_id", ""))
            if oid and oid.lower() in raw.lower():
                return order
        # 序号：1 / 第2笔 / 第二个 / #3
        num_text = raw.replace("#", "")
        idx = None
        digits = "".join(ch for ch in num_text if ch.isdigit())
        if digits:
            idx = int(digits)
        else:
            for ch in num_text:
                if ch in _CN_NUM:
                    idx = _CN_NUM[ch]
                    break
        if idx is not None and 1 <= idx <= len(self.orders):
            return self.orders[idx - 1]
        return None

    def _order_by_id(self, order_id: str) -> dict | None:
        for order in self.orders:
            if str(order.get("order_id")) == str(order_id):
                return order
        return None

    # ---------- 对外入口 ----------
    def handle(self, message: str) -> WorkflowReply:
        text = (message or "").strip()
        if self.state in TERMINAL_STATES:
            done = self.state == "done"
            return WorkflowReply(
                state=self.state,
                action="done" if done else "cancel",
                prompt="该退款流程已结束，不能回退；如需重新办理请开启新会话。",
                slots=dict(self.slots),
                order=self._order_by_id(self.slots.get("order_id", "")),
            )

        if self.state == "idle":
            self._to("awaiting_order")
            try:
                self.orders = list(self.list_orders() or [])
            except Exception as exc:  # noqa: BLE001 - 工具失败转用户提示
                self._to("cancelled")
                return WorkflowReply(
                    state=self.state, action="error",
                    prompt=f"查询订单失败：{exc}，暂时无法办理退款。",
                    slots=dict(self.slots),
                )
            if not self.orders:
                self._to("cancelled")
                return WorkflowReply(
                    state=self.state, action="cancel",
                    prompt="当前没有可退订单。",
                    slots=dict(self.slots),
                )
            return WorkflowReply(
                state=self.state, action="ask",
                prompt=self._order_prompt(),
                slots=dict(self.slots),
            )

        if self.state == "awaiting_order":
            picked = self._parse_order_choice(text)
            if picked is None:
                return WorkflowReply(
                    state=self.state, action="ask",
                    prompt=(
                        "没识别到具体订单，请回复序号（如「第 2 笔」）"
                        f"或订单号：\n{self._order_prompt()}"
                    ),
                    slots=dict(self.slots),
                )
            self.slots["order_id"] = str(picked.get("order_id"))
            self._to("awaiting_reason")
            return WorkflowReply(
                state=self.state, action="ask",
                prompt="请说明退款原因。",
                slots=dict(self.slots),
                order=picked,
            )

        if self.state == "awaiting_reason":
            if not text:
                return WorkflowReply(
                    state=self.state, action="ask",
                    prompt="请说明退款原因。",
                    slots=dict(self.slots),
                )
            self.slots["reason"] = text
            self._to("awaiting_confirm")
            order = self._order_by_id(self.slots["order_id"]) or {}
            return WorkflowReply(
                state=self.state, action="confirm",
                prompt=(
                    f"确认对「{order.get('title', self.slots['order_id'])}」"
                    f"（¥{order.get('price', '?')}）退款吗？回复「确认」或「取消」。"
                ),
                slots=dict(self.slots),
                order=order,
            )

        if self.state == "awaiting_confirm":
            low = text.lower()
            if any(w in low for w in _NO):
                self.slots["confirmed"] = False
                self._to("cancelled")
                return WorkflowReply(
                    state=self.state, action="cancel",
                    prompt="已取消退款。",
                    slots=dict(self.slots),
                    order=self._order_by_id(self.slots.get("order_id", "")),
                )
            if not any(w in low for w in _YES):
                return WorkflowReply(
                    state=self.state, action="ask",
                    prompt="请回复「确认」执行退款，或回复「取消」放弃。",
                    slots=dict(self.slots),
                    order=self._order_by_id(self.slots.get("order_id", "")),
                )
            self.slots["confirmed"] = True
            self._to("processing")
            order = self._order_by_id(self.slots["order_id"]) or {}
            idem_key = str(self.slots.get("idempotency_key") or "").strip()
            if not idem_key:
                idem_key = (
                    f"refund:{self.slots['order_id']}:{self.slots['reason']}"
                )[:120]
                self.slots["idempotency_key"] = idem_key
            try:
                self.refund(
                    self.slots["order_id"], self.slots["reason"],
                    idempotency_key=idem_key,
                )
            except Exception as exc:  # noqa: BLE001 - 失败回到确认态可重试
                self._to("awaiting_confirm")
                return WorkflowReply(
                    state=self.state, action="error",
                    prompt=f"退款执行失败：{exc}，可回复「确认」重试或「取消」。",
                    slots=dict(self.slots),
                    order=order,
                )
            self._to("done")
            return WorkflowReply(
                state=self.state, action="done",
                prompt="退款已提交成功。",
                slots=dict(self.slots),
                order=order,
            )

        # processing 不应在同步 handle 中停留；兜底错误
        return WorkflowReply(
            state=self.state, action="error",
            prompt=f"未知状态：{self.state}",
            slots=dict(self.slots),
        )
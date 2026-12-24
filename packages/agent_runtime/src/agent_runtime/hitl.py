"""4.7 中断恢复（HITL）：敏感操作（退款）先暂停等人工确认，再从断点继续。

状态存在 SQLite 检查点（`SqliteSaver`）里，key 是 `thread_id`：
    checkpoints / writes 表由 langgraph-checkpoint-sqlite 自动建。
进程重启后，只要用同一个 sqlite 文件和同一个 thread_id 重新编译状态图，
`Command(resume={...})` 就能从 `interrupt()` 的断点继续执行。
"""
import operator
import sqlite3
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt


class RefundHitlState(TypedDict, total=False):
    order_id: str
    amount: float
    reason: str
    approved: bool
    decision: dict[str, Any]
    status: str
    result: str
    audit: Annotated[list[str], operator.add]


def _normalize_decision(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return {
            "approved": bool(value.get("approved")),
            "comment": str(value.get("comment", "")),
        }
    return {"approved": bool(value), "comment": ""}


def build_refund_hitl_graph(
    execute_refund: Callable[[str, float, str], Any],
    checkpointer: SqliteSaver,
):
    """编译带人工确认的退款状态图；execute_refund 只在 approved 后调用一次。"""

    def prepare(state: RefundHitlState) -> RefundHitlState:
        order_id = str(state.get("order_id") or "").strip()
        try:
            amount = float(state.get("amount") or 0)
        except (TypeError, ValueError):
            amount = 0.0
        if not order_id or amount <= 0:
            return {
                "status": "failed",
                "result": "invalid_refund_request",
                "audit": ["prepare:invalid"],
            }
        return {"status": "pending_review", "audit": ["prepare:ok"]}

    def human_review(state: RefundHitlState) -> RefundHitlState:
        # 第一次执行到这里会抛 GraphInterrupt，把 payload 交给调用方；
        # 人工 resume 时 interrupt() 返回 resume 的值，从这里继续往下走。
        decision = _normalize_decision(interrupt({
            "action": "refund",
            "order_id": state.get("order_id"),
            "amount": state.get("amount"),
            "reason": state.get("reason", ""),
            "question": "确认执行这笔退款吗？",
        }))
        return {
            "approved": decision["approved"],
            "decision": decision,
            "audit": [
                "human_review:" + ("approved" if decision["approved"] else "rejected")
            ],
        }

    def execute(state: RefundHitlState) -> RefundHitlState:
        try:
            res = execute_refund(
                str(state.get("order_id") or ""),
                float(state.get("amount") or 0),
                str(state.get("reason") or ""),
            )
            return {
                "status": "done",
                "result": str(res),
                "audit": ["execute:ok"],
            }
        except Exception as exc:  # noqa: BLE001 - 失败落状态，不吞异常信息
            return {
                "status": "failed",
                "result": f"execute_error: {exc}",
                "audit": ["execute:error"],
            }

    def reject(state: RefundHitlState) -> RefundHitlState:
        return {
            "status": "cancelled",
            "result": "rejected_by_human",
            "audit": ["reject"],
        }

    def _after_prepare(state: RefundHitlState) -> str:
        return "human_review" if state.get("status") == "pending_review" else "reject"

    def _after_review(state: RefundHitlState) -> str:
        return "execute" if state.get("approved") else "reject"

    builder = StateGraph(RefundHitlState)
    builder.add_node("prepare", prepare)
    builder.add_node("human_review", human_review)
    builder.add_node("execute", execute)
    builder.add_node("reject", reject)
    builder.add_edge(START, "prepare")
    builder.add_conditional_edges("prepare", _after_prepare, {
        "human_review": "human_review", "reject": "reject",
    })
    builder.add_conditional_edges("human_review", _after_review, {
        "execute": "execute", "reject": "reject",
    })
    builder.add_edge("execute", END)
    builder.add_edge("reject", END)
    return builder.compile(checkpointer=checkpointer)


def open_sqlite_checkpointer(db_path: str | Path) -> tuple[sqlite3.Connection, SqliteSaver]:
    """打开（或创建）SQLite 检查点库；返回连接和 saver，调用方负责 close。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    saver = SqliteSaver(conn)
    setup = getattr(saver, "setup", None)
    if callable(setup):
        setup()
    return conn, saver


def thread_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": str(thread_id)}}


def start_refund(graph, thread_id: str, *, order_id: str,
                 amount: float, reason: str = "") -> RefundHitlState:
    """跑到 human_review 的 interrupt() 暂停，返回带 __interrupt__ 的状态。"""
    return graph.invoke(
        {
            "order_id": order_id,
            "amount": amount,
            "reason": reason,
            "audit": [],
        },
        config=thread_config(thread_id),
    )


def resume_refund(graph, thread_id: str, decision: Any) -> RefundHitlState:
    """人工确认/拒绝后从断点继续；decision 可为 {"approved": bool} 或 bool。"""
    payload = _normalize_decision(decision)
    return graph.invoke(
        Command(resume=payload),
        config=thread_config(thread_id),
    )
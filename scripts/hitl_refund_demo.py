"""第八章最小 HITL 演示：退款先暂停，等人工确认后再执行或拒绝。

这是独立模块演示入口，不接入主对话链路。运行：
    .venv\\Scripts\\python.exe scripts/hitl_refund_demo.py --decision approve
    .venv\\Scripts\\python.exe scripts/hitl_refund_demo.py --decision reject
"""
from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from agent_runtime.hitl import (
    build_refund_hitl_graph,
    open_sqlite_checkpointer,
    resume_refund,
    start_refund,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HITL refund demo (pause -> human confirm)")
    parser.add_argument("--decision", choices=("approve", "reject"), default="approve")
    parser.add_argument("--order-id", default="ORDER-DEMO-1001")
    parser.add_argument("--amount", type=float, default=199.0)
    parser.add_argument("--reason", default="演示：用户申请退款")
    parser.add_argument("--thread-id", default="demo-refund-thread")
    args = parser.parse_args(argv)

    executed: list[tuple[str, float, str]] = []

    def execute_refund(order_id: str, amount: float, reason: str) -> str:
        executed.append((order_id, amount, reason))
        return f"refunded:{order_id}:{amount:.2f}"

    with tempfile.TemporaryDirectory(prefix="hitl_demo_") as tmp:
        db_path = Path(tmp) / "checkpoints.sqlite"
        conn, saver = open_sqlite_checkpointer(db_path)
        try:
            graph = build_refund_hitl_graph(execute_refund, saver)
            paused = start_refund(
                graph, args.thread_id,
                order_id=args.order_id, amount=args.amount, reason=args.reason,
            )
            print(f"paused_status={paused.get('status')}")
            print(f"interrupted={bool(paused.get('__interrupt__'))}")
            approved = args.decision == "approve"
            print(f"decision={args.decision}")
            final = resume_refund(
                graph, args.thread_id,
                {"approved": approved, "comment": "demo human review"},
            )
            print(f"final_status={final.get('status')}")
            print(f"result={final.get('result')}")
            print(f"executed_count={len(executed)}")
            print("audit=" + " -> ".join(final.get("audit", [])))
        finally:
            conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
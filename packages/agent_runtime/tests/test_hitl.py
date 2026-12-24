from agent_runtime.hitl import (
    build_refund_hitl_graph,
    open_sqlite_checkpointer,
    resume_refund,
    start_refund,
)


def test_refund_pauses_before_execution_and_resumes_after_restart(tmp_path):
    db = tmp_path / "hitl.sqlite"
    executed = []

    def execute_refund(order_id, amount, reason):
        executed.append((order_id, amount, reason))
        return {"refund_id": "R-001"}

    conn1, saver1 = open_sqlite_checkpointer(db)
    graph1 = build_refund_hitl_graph(execute_refund, saver1)
    paused = start_refund(graph1, "thread-1", order_id="ORD-002",
                          amount=299, reason="买错了")
    assert paused.get("__interrupt__")
    assert paused["status"] == "pending_review"
    assert executed == []  # 未确认绝不执行
    conn1.close()

    # 模拟进程重启：重新打开同一个 sqlite 文件、重新编译状态图
    conn2, saver2 = open_sqlite_checkpointer(db)
    graph2 = build_refund_hitl_graph(execute_refund, saver2)
    done = resume_refund(graph2, "thread-1", {"approved": True, "comment": "同意"})
    assert done["status"] == "done"
    assert executed == [("ORD-002", 299.0, "买错了")]
    assert "execute:ok" in done["audit"]
    assert "human_review:approved" in done["audit"]
    conn2.close()


def test_refund_rejected_by_human_never_executes(tmp_path):
    db = tmp_path / "hitl_reject.sqlite"
    executed = []

    def execute_refund(order_id, amount, reason):
        executed.append(order_id)
        return {"ok": True}

    conn, saver = open_sqlite_checkpointer(db)
    graph = build_refund_hitl_graph(execute_refund, saver)
    paused = start_refund(graph, "thread-reject", order_id="ORD-001",
                          amount=5999, reason="不想要")
    assert paused.get("__interrupt__")
    out = resume_refund(graph, "thread-reject", {"approved": False})
    assert out["status"] == "cancelled"
    assert out["result"] == "rejected_by_human"
    assert executed == []
    conn.close()


def test_invalid_request_does_not_interrupt(tmp_path):
    db = tmp_path / "hitl_invalid.sqlite"
    executed = []

    conn, saver = open_sqlite_checkpointer(db)
    graph = build_refund_hitl_graph(
        lambda *a: executed.append(a), saver
    )
    out = start_refund(graph, "thread-invalid", order_id="", amount=0)
    assert not out.get("__interrupt__")
    assert out["status"] == "cancelled"
    assert out["result"] == "rejected_by_human"
    assert executed == []
    conn.close()


def test_execute_failure_is_recorded_not_raised(tmp_path):
    db = tmp_path / "hitl_fail.sqlite"

    def boom(order_id, amount, reason):
        raise RuntimeError("银行接口超时")

    conn, saver = open_sqlite_checkpointer(db)
    graph = build_refund_hitl_graph(boom, saver)
    start_refund(graph, "thread-fail", order_id="ORD-003", amount=39)
    out = resume_refund(graph, "thread-fail", {"approved": True})
    assert out["status"] == "failed"
    assert "银行接口超时" in out["result"]
    conn.close()
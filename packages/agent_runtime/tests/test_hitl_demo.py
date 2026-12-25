"""End-to-end smoke test for the standalone HITL refund demo script."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "hitl_refund_demo.py"


def _run(decision: str) -> dict[str, str]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--decision", decision],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    parsed: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            parsed[key] = value
    return parsed


def test_hitl_demo_pause_then_approve_executes_once():
    out = _run("approve")
    assert out["paused_status"] == "pending_review"
    assert out["interrupted"] == "True"
    assert out["decision"] == "approve"
    assert out["final_status"] == "done"
    assert out["result"].startswith("refunded:ORDER-DEMO-1001")
    assert out["executed_count"] == "1"
    assert "human_review:approved" in out["audit"]


def test_hitl_demo_reject_does_not_execute_refund():
    out = _run("reject")
    assert out["paused_status"] == "pending_review"
    assert out["interrupted"] == "True"
    assert out["final_status"] == "cancelled"
    assert out["result"] == "rejected_by_human"
    assert out["executed_count"] == "0"
    assert "human_review:rejected" in out["audit"]
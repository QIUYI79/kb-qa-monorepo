"""Smoke test for the standalone RefundWorkflow demo script (ch12, independent module)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "refund_workflow_demo.py"


def _run_json(*args: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_refund_workflow_demo_covers_happy_terminal_empty_and_idempotency():
    out = _run_json("--json")

    happy = out["happy_path"]
    assert happy["states"] == [
        "idle", "awaiting_order", "awaiting_reason", "awaiting_confirm", "done",
    ]
    assert happy["final_state"] == "done"
    assert happy["downstream_calls"] == 1
    assert happy["idempotency_key"] == "refund:ORD-DEMO-002:买错了"

    cancel = out["cancel_terminal"]
    assert cancel["final_state"] == "cancelled"
    assert cancel["is_terminal"] is True
    assert cancel["terminal_blocked"] is True
    assert cancel["downstream_calls"] == 0

    empty = out["empty_orders"]
    assert empty["first_state"] == "cancelled"
    assert empty["first_action"] == "cancel"
    assert empty["no_refundable_orders"] is True
    assert empty["terminal_blocked"] is True
    assert empty["downstream_calls"] == 0

    idem = out["idempotency"]
    assert idem["first_attempt_state"] == "awaiting_confirm"
    assert idem["first_attempt_action"] == "error"
    assert idem["final_state"] == "done"
    assert idem["downstream_calls"] == 2
    assert idem["same_key_on_retry"] is True
    assert idem["replay_reused"] is True
    assert idem["replay_result"] == {"ok": True, "refund_id": "R-ok"}


def test_refund_workflow_demo_single_scenario_json():
    out = _run_json("--scenario", "cancel_terminal", "--json")
    assert out["final_state"] == "cancelled"
    assert out["terminal_blocked"] is True
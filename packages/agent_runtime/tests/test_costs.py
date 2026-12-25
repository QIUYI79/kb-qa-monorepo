"""Tests for token pricing and cost aggregation."""
from __future__ import annotations

import json

from agent_runtime.costs import (
    MODEL_PRICE,
    build_report,
    estimate_cost,
    load_records,
    render_table,
    summarize,
)


def test_estimate_cost_known_and_unknown():
    cost = estimate_cost("deepseek-ai/DeepSeek-V3", 1_000_000, 1_000_000)
    assert cost == 10.0
    assert round(estimate_cost("Qwen/Qwen2.5-7B-Instruct", 1000, 1000), 6) == 0.00072
    assert estimate_cost("unknown-model", 100, 100) is None
    assert estimate_cost(None, 100, 100) is None
    assert "deepseek-ai/DeepSeek-V3" in MODEL_PRICE


def test_load_records_skips_bad_lines(tmp_path):
    p = tmp_path / "calls.jsonl"
    p.write_text(
        '\n{"feature": "a", "model": "deepseek-ai/DeepSeek-V3", "prompt_tokens": 10, "completion_tokens": 5}\n'
        'not json\n[1, 2]\n'
        '{"feature": "b", "ok": false, "prompt_tokens": 0, "completion_tokens": 0}\n',
        encoding="utf-8-sig",
    )
    records, bad = load_records(p)
    assert len(records) == 2
    assert bad == 2
    assert load_records(tmp_path / "missing.jsonl") == ([], 0)


def test_summarize_and_render_table():
    records = [
        {"feature": "rag", "model": "deepseek-ai/DeepSeek-V3",
         "prompt_tokens": 1000, "completion_tokens": 500, "latency_ms": 100, "ok": True},
        {"feature": "rag", "model": "deepseek-ai/DeepSeek-V3",
         "prompt_tokens": 1000, "completion_tokens": 500, "latency_ms": 300, "ok": False},
        {"feature": "other", "model": "unknown", "prompt_tokens": 100,
         "completion_tokens": 10, "latency_ms": None},
    ]
    rows = summarize(records, "feature")
    assert [r["name"] for r in rows] == ["rag", "other"]
    rag = rows[0]
    assert rag["calls"] == 2 and rag["fails"] == 1
    assert rag["total_tokens"] == 3000
    assert rag["avg_latency_ms"] == 200.0
    assert rag["cost_yuan"] == round(2 * (0.002 + 0.004), 6)
    assert rows[1]["cost_yuan"] is None
    table = render_table(rows, "feature")
    assert "| feature | calls |" in table
    assert "rag" in table and "| - |" in table


def test_build_report_sections(tmp_path):
    p = tmp_path / "calls.jsonl"
    p.write_text(
        json.dumps({"feature": "rag", "model": "deepseek-ai/DeepSeek-V3",
                    "prompt_tokens": 1000, "completion_tokens": 100,
                    "latency_ms": 50, "ok": True, "session_id": "s1",
                    "user_id": "u1", "trace_id": "tr_1"}) + "\n",
        encoding="utf-8",
    )
    report = build_report(p)
    assert "按 feature" in report and "按 session_id" in report
    assert "按 user_id" in report and "按 trace_id" in report
    assert "最贵请求类型" in report and "rag" in report
    assert "总调用 1 次" in report and "费用合计" in report
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert "没有可汇总的记录" in build_report(empty)
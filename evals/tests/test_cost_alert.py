"""Tests for scripts/llm_cost_alert.py (pure aggregation + CLI exit codes)."""
from __future__ import annotations

import json

from scripts import llm_cost_alert as alert

DEEPSEEK = "deepseek-ai/DeepSeek-V3"
QWEN = "Qwen/Qwen2.5-7B-Instruct"


def _rec(ts: str, model: str = DEEPSEEK, prompt: int = 0, completion: int = 0) -> dict:
    return {
        "ts": ts,
        "feature": "rag",
        "model": model,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "ok": True,
    }


def test_daily_timezone_grouping_and_unpriced_warning():
    records = [
        _rec("2026-12-25T15:30:00+00:00", DEEPSEEK, 1_000_000, 0),  # 北京 12-25 23:30 -> 2 元
        _rec("2026-12-25T16:30:00+00:00", QWEN, 1_000_000, 0),      # 北京 12-26 00:30 -> 0.36 元
        _rec("2026-12-26T10:00:00+08:00", "unknown/model", 100, 100),
    ]
    report = alert.build_alert_report(records, daily_budget=5.0, total_budget=10.0)
    assert report["total"]["cost_yuan"] == 2.36
    assert report["total"]["unpriced_calls"] == 1
    by_day = {row["date"]: row for row in report["daily"]}
    assert set(by_day) == {"2026-12-25", "2026-12-26"}
    assert by_day["2026-12-25"]["cost_yuan"] == 2.0
    assert by_day["2026-12-26"]["cost_yuan"] == 0.36
    assert any("未登记价格" in w for w in report["warnings"])
    assert report["alerts"] == []  # 2.36 <= 10, daily <= 5


def test_thresholds_trigger_and_boundary():
    records = [
        _rec("2026-12-25T10:00:00+08:00", DEEPSEEK, 1_000_000, 0),  # 2.0
        _rec("2026-12-26T10:00:00+08:00", DEEPSEEK, 0, 1_000_000),  # 8.0
    ]
    exact = alert.build_alert_report(records, daily_budget=10.0, total_budget=10.0)
    assert exact["total"]["alert"] is False
    assert exact["alerts"] == []  # 等于阈值不告警，超过才告警

    over = alert.build_alert_report(records, daily_budget=5.0, total_budget=9.99)
    assert over["total"]["alert"] is True
    assert over["alerts"] == [
        {"scope": "total", "date": None, "cost_yuan": 10.0,
         "budget_yuan": 9.99, "over_yuan": 0.01},
        {"scope": "daily", "date": "2026-12-26", "cost_yuan": 8.0,
         "budget_yuan": 5.0, "over_yuan": 3.0},
    ]


def test_daily_alert_triggered_only_for_over_budget_day():
    records = [
        _rec("2026-12-25T10:00:00+08:00", DEEPSEEK, 1_000_000, 0),  # 2.0
        _rec("2026-12-26T10:00:00+08:00", DEEPSEEK, 0, 1_000_000),  # 8.0
    ]
    report = alert.build_alert_report(records, daily_budget=5.0)
    assert [(a["scope"], a["date"], a["cost_yuan"], a["over_yuan"]) for a in report["alerts"]] == [
        ("daily", "2026-12-26", 8.0, 3.0)
    ]


def test_cli_exit_codes_and_json(tmp_path, capsys):
    log = tmp_path / "llm_calls.jsonl"
    log.write_text(
        "\n".join([
            json.dumps(_rec("2026-12-25T10:00:00+08:00", DEEPSEEK, 0, 1_000_000)),
            "bad-json-line",
        ]) + "\n",
        encoding="utf-8",
    )

    code = alert.main(["--log", str(log), "--total-budget", "5", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert code == alert.EXIT_ALERT == 2
    assert out["total"]["cost_yuan"] == 8.0
    assert out["total"]["alert"] is True
    assert any("坏行 1 条" in w for w in out["warnings"])
    assert "本地估算" in out["disclaimer"]
    assert "不是云账单" in out["disclaimer"]

    code_ok = alert.main(["--log", str(log), "--total-budget", "8.0"])
    text = capsys.readouterr().out
    assert code_ok == alert.EXIT_OK == 0
    assert "未触发阈值" in text and "不是云账单" in text

    code_missing = alert.main(["--log", str(tmp_path / "nope.jsonl"), "--total-budget", "1"])
    assert code_missing == alert.EXIT_INPUT_ERROR == 1
    assert "不存在" in capsys.readouterr().err

    code_negative = alert.main(["--log", str(log), "--daily-budget", "-1"])
    assert code_negative == alert.EXIT_INPUT_ERROR
    assert "不能为负数" in capsys.readouterr().err


def test_empty_log_ok(tmp_path, capsys):
    log = tmp_path / "empty.jsonl"
    log.write_text("", encoding="utf-8")
    code = alert.main(["--log", str(log), "--daily-budget", "0", "--total-budget", "0"])
    assert code == alert.EXIT_OK
    assert "没有可汇总的记录" in capsys.readouterr().out
r"""llm_cost_alert: 按日 / 总费用阈值检查 logs/llm_calls.jsonl，超预算时告警。

用法（在仓库根目录）：
    .\.venv\Scripts\python.exe scripts\llm_cost_alert.py --daily-budget 1 --total-budget 10
    .\.venv\Scripts\python.exe scripts\llm_cost_alert.py --total-budget 0.05 --json

口径与边界：
- 费用是按 `agent_runtime.costs.MODEL_PRICE` 静态价格表的**本地估算，不是云账单**；
  未登记价格的模型只统计 token、不计费用，会在 warnings 里明确提示。
- 日期按 `--tz-offset-hours`（默认 +8，即北京时间）把记录里的 `ts` 归到自然日。
- 退出码：0 = 未超阈值（或未给阈值）；2 = 至少一个阈值被超过；1 = 输入错误（如日志不存在）。
- 阈值判断使用四舍五入到 6 位小数后的金额，`cost > budget` 才告警。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "packages" / "agent_runtime" / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agent_runtime.costs import estimate_cost, load_records  # noqa: E402

DEFAULT_LOG = Path(__file__).resolve().parents[1] / "logs" / "llm_calls.jsonl"
DISCLAIMER = "本地估算，不是云账单：按仓库静态价格表折算，未登记模型不计费用。"
EXIT_OK = 0
EXIT_INPUT_ERROR = 1
EXIT_ALERT = 2


def _safe_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _record_day(rec: dict, tz_offset_hours: float = 8.0) -> str:
    raw = rec.get("ts")
    if not isinstance(raw, str) or not raw.strip():
        return "unknown"
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return "unknown"
    target_tz = timezone(timedelta(hours=tz_offset_hours))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=target_tz)
    return dt.astimezone(target_tz).date().isoformat()


def build_alert_report(
    records: list[dict],
    *,
    daily_budget: float | None = None,
    total_budget: float | None = None,
    tz_offset_hours: float = 8.0,
    bad_lines: int = 0,
) -> dict:
    """Aggregate costs and evaluate thresholds without reading files/network."""
    days: dict[str, dict] = defaultdict(
        lambda: {"calls": 0, "cost": 0.0, "priced_calls": 0, "unpriced_calls": 0}
    )
    total_cost = 0.0
    prompt_tokens = 0
    completion_tokens = 0
    priced_calls = 0
    unpriced_calls = 0
    unknown_day_calls = 0

    for rec in records:
        if not isinstance(rec, dict):
            continue
        day = _record_day(rec, tz_offset_hours)
        if day == "unknown":
            unknown_day_calls += 1
        bucket = days[day]
        bucket["calls"] += 1

        prompt = _safe_int(rec.get("prompt_tokens"))
        completion = _safe_int(rec.get("completion_tokens"))
        prompt_tokens += prompt
        completion_tokens += completion
        cost = estimate_cost(rec.get("model"), prompt, completion)
        if cost is None:
            unpriced_calls += 1
            bucket["unpriced_calls"] += 1
        else:
            priced_calls += 1
            bucket["priced_calls"] += 1
            total_cost += cost
            bucket["cost"] += cost

    total_cost_rounded = round(total_cost, 6)
    daily_rows: list[dict] = []
    for day in sorted(days, key=lambda name: (name == "unknown", name)):
        b = days[day]
        cost_rounded = round(b["cost"], 6)
        alert = daily_budget is not None and cost_rounded > daily_budget
        daily_rows.append({
            "date": day,
            "calls": b["calls"],
            "priced_calls": b["priced_calls"],
            "unpriced_calls": b["unpriced_calls"],
            "cost_yuan": cost_rounded,
            "budget_yuan": daily_budget,
            "alert": alert,
        })

    total_alert = total_budget is not None and total_cost_rounded > total_budget
    alerts: list[dict] = []
    if total_alert:
        alerts.append({
            "scope": "total",
            "date": None,
            "cost_yuan": total_cost_rounded,
            "budget_yuan": total_budget,
            "over_yuan": round(total_cost_rounded - total_budget, 6),
        })
    for row in daily_rows:
        if row["alert"]:
            alerts.append({
                "scope": "daily",
                "date": row["date"],
                "cost_yuan": row["cost_yuan"],
                "budget_yuan": daily_budget,
                "over_yuan": round(row["cost_yuan"] - daily_budget, 6),
            })

    warnings: list[str] = []
    if bad_lines:
        warnings.append(f"坏行 {bad_lines} 条已跳过（不是合法 JSON 对象）")
    if unpriced_calls:
        warnings.append(
            f"有 {unpriced_calls} 条调用使用未登记价格的模型，费用未计入，"
            "实际总额可能被低估"
        )
    if unknown_day_calls:
        warnings.append(
            f"有 {unknown_day_calls} 条记录缺少可解析的 ts，日汇总归入 unknown"
        )

    return {
        "disclaimer": DISCLAIMER,
        "tz_offset_hours": tz_offset_hours,
        "total": {
            "calls": len(records),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "priced_calls": priced_calls,
            "unpriced_calls": unpriced_calls,
            "cost_yuan": total_cost_rounded,
            "budget_yuan": total_budget,
            "alert": total_alert,
        },
        "daily": daily_rows,
        "alerts": alerts,
        "warnings": warnings,
    }


def render_alert_text(report: dict, log_path: str | Path = "") -> str:
    total = report["total"]
    lines = [
        "# LLM 成本告警（本地估算）",
        DISCLAIMER,
    ]
    if log_path:
        lines.append(f"日志：`{log_path}`")
    lines.append(
        f"总调用 {total['calls']} 次；费用合计 ¥{total['cost_yuan']:.6f}"
        + (
            f"；总预算 ¥{total['budget_yuan']:.6f}"
            if total["budget_yuan"] is not None
            else "；未设置总预算"
        )
    )
    lines.append("\n## 按日")
    if report["daily"]:
        lines.append("| 日期 | calls | priced | unpriced | 费用(元) | 日预算(元) | 告警 |")
        lines.append("|---|---:|---:|---:|---:|---:|---|")
        for row in report["daily"]:
            budget = "-" if row["budget_yuan"] is None else f"{row['budget_yuan']:.6f}"
            lines.append(
                f"| {row['date']} | {row['calls']} | {row['priced_calls']} | "
                f"{row['unpriced_calls']} | {row['cost_yuan']:.6f} | {budget} | "
                f"{'YES' if row['alert'] else 'no'} |"
            )
    else:
        lines.append("（没有可汇总的记录）")
    lines.append("\n## 告警")
    if report["alerts"]:
        for item in report["alerts"]:
            scope = "总费用" if item["scope"] == "total" else f"日费用 {item['date']}"
            lines.append(
                f"- {scope}：¥{item['cost_yuan']:.6f} 超过预算 "
                f"¥{item['budget_yuan']:.6f}（超出 ¥{item['over_yuan']:.6f}）"
            )
    else:
        lines.append("- 未触发阈值")
    if report["warnings"]:
        lines.append("\n## 提醒")
        for warning in report["warnings"]:
            lines.append(f"- {warning}")
    return "\n".join(lines)


def _non_negative_budget(name: str, value: float | None) -> float | None:
    if value is None:
        return None
    if value < 0:
        raise ValueError(f"{name} 不能为负数")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM 成本阈值告警（本地估算，不是云账单）")
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="llm_calls.jsonl 路径")
    parser.add_argument("--daily-budget", type=float, default=None, help="单日费用阈值（元）")
    parser.add_argument("--total-budget", type=float, default=None, help="总费用阈值（元）")
    parser.add_argument("--tz-offset-hours", type=float, default=8.0,
                        help="按哪个时区归日，默认 8（北京时间）")
    parser.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON")
    args = parser.parse_args(argv)

    try:
        daily_budget = _non_negative_budget("--daily-budget", args.daily_budget)
        total_budget = _non_negative_budget("--total-budget", args.total_budget)
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    log_path = Path(args.log)
    if not log_path.is_file():
        print(f"日志文件不存在：{log_path}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    records, bad_lines = load_records(log_path)
    report = build_alert_report(
        records,
        daily_budget=daily_budget,
        total_budget=total_budget,
        tz_offset_hours=args.tz_offset_hours,
        bad_lines=bad_lines,
    )
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_alert_text(report, log_path))
    return EXIT_ALERT if report["alerts"] else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
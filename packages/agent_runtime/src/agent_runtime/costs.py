"""Token pricing and cost aggregation shared by scripts and evaluations.

Prices are CNY per 1M tokens (queried 2026-12-23 from SiliconFlow docs).
Unregistered models still count tokens but cost is ``None`` ("-" in reports).
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

MODEL_PRICE: dict[str, dict[str, float]] = {
    "deepseek-ai/DeepSeek-V3": {"in": 2.0, "out": 8.0},
    "Qwen/Qwen2.5-7B-Instruct": {"in": 0.36, "out": 0.36},
}


def estimate_cost(model: str | None, prompt_tokens: int,
                  completion_tokens: int) -> float | None:
    price = MODEL_PRICE.get(model or "")
    if not price:
        return None
    return (prompt_tokens / 1e6 * price["in"]
            + completion_tokens / 1e6 * price["out"])


def load_records(path: str | Path) -> tuple[list[dict], int]:
    """Read llm_calls.jsonl; skip blank lines, count bad lines, missing -> []."""
    p = Path(path)
    records: list[dict] = []
    bad = 0
    if not p.exists():
        return records, bad
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(rec, dict):
            records.append(rec)
        else:
            bad += 1
    return records, bad


def summarize(records: list[dict], key: str) -> list[dict]:
    groups: dict[str, dict] = defaultdict(
        lambda: {"calls": 0, "fails": 0, "prompt": 0, "completion": 0,
                 "latency": [], "cost": 0.0, "priced": False}
    )
    for rec in records:
        name = rec.get(key) or "unknown"
        g = groups[str(name)]
        g["calls"] += 1
        if not rec.get("ok", True):
            g["fails"] += 1
        prompt = int(rec.get("prompt_tokens") or 0)
        completion = int(rec.get("completion_tokens") or 0)
        g["prompt"] += prompt
        g["completion"] += completion
        if rec.get("latency_ms") is not None:
            g["latency"].append(float(rec["latency_ms"]))
        cost = estimate_cost(rec.get("model"), prompt, completion)
        if cost is not None:
            g["cost"] += cost
            g["priced"] = True
    rows = []
    for name, g in sorted(groups.items(), key=lambda kv: (-kv[1]["calls"], kv[0])):
        lat = g["latency"]
        rows.append({
            "name": name,
            "calls": g["calls"],
            "fails": g["fails"],
            "prompt_tokens": g["prompt"],
            "completion_tokens": g["completion"],
            "total_tokens": g["prompt"] + g["completion"],
            "avg_latency_ms": round(sum(lat) / len(lat), 1) if lat else None,
            "cost_yuan": round(g["cost"], 6) if g["priced"] else None,
        })
    return rows


def render_table(rows: list[dict], key: str = "name") -> str:
    head = (f"| {key} | calls | fails | prompt_tokens | completion_tokens | "
            "total_tokens | avg_latency_ms | 费用(元) |")
    sep = "|---|---:|---:|---:|---:|---:|---:|---:|"
    lines = []
    for row in rows:
        cost = "-" if row["cost_yuan"] is None else f"{row['cost_yuan']:.6f}"
        lat = "-" if row["avg_latency_ms"] is None else str(row["avg_latency_ms"])
        lines.append(
            f"| {row['name']} | {row['calls']} | {row['fails']} | "
            f"{row['prompt_tokens']} | {row['completion_tokens']} | "
            f"{row['total_tokens']} | {lat} | {cost} |"
        )
    return "\n".join([head, sep, *lines])


def build_report(path: str | Path) -> str:
    p = Path(path)
    records, bad = load_records(p)
    parts = [f"# LLM 成本报表\n",
             f"日志：`{p}`；有效记录 {len(records)} 条；坏行 {bad} 条。\n"]
    if not records:
        parts.append("没有可汇总的记录（先跑一次带 LLM 的请求，或检查 --log 路径）。")
        return "\n".join(parts)

    feature_rows = summarize(records, "feature")
    parts.append("\n## 按 feature\n")
    parts.append(render_table(feature_rows, "feature"))
    parts.append("\n## 按 model\n")
    parts.append(render_table(summarize(records, "model"), "model"))
    parts.append("\n## 按 session_id（会话）\n")
    parts.append(render_table(summarize(records, "session_id"), "session_id"))
    parts.append("\n## 按 user_id（用户）\n")
    parts.append(render_table(summarize(records, "user_id"), "user_id"))
    trace_rows = summarize(records, "trace_id")
    parts.append("\n## 按 trace_id（Top 10，按调用数）\n")
    parts.append(render_table(trace_rows[:10], "trace_id"))

    priced_features = [r for r in feature_rows if r["cost_yuan"] is not None]
    parts.append("\n## 结论\n")
    if priced_features:
        top = max(priced_features, key=lambda r: r["cost_yuan"])
        parts.append(
            f"- 最贵请求类型（feature）：`{top['name']}`，"
            f"费用 {top['cost_yuan']:.6f} 元 / {top['calls']} 次调用"
            f"（均 {top['total_tokens'] / max(1, top['calls']):.0f} token/次）。"
        )
    else:
        parts.append("- 未登记价格的模型不计算费用。")
    total_cost = 0.0
    priced = False
    for rec in records:
        cost = estimate_cost(rec.get("model"), int(rec.get("prompt_tokens") or 0),
                             int(rec.get("completion_tokens") or 0))
        if cost is not None:
            total_cost += cost
            priced = True
    parts.append(f"- 总调用 {len(records)} 次，失败 {sum(1 for r in records if not r.get('ok', True))} 次")
    parts.append(f"- 费用合计：{'%.6f 元' % total_cost if priced else '未登记价格的模型不计算'}")
    return "\n".join(parts)
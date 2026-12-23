r"""llm_cost_report: 汇总 logs/llm_calls.jsonl，按 feature / model 出 token 与费用表。

用法（在仓库根目录）：
    .\.venv\Scripts\python.exe scripts\llm_cost_report.py
    .\.venv\Scripts\python.exe scripts\llm_cost_report.py --log logs\llm_calls.jsonl

记录来源：packages/agent_runtime/.../llm.py 的 log_llm_call 与
services/kb-qa/app/services/llm_call_log.py 的 log_llm_call，字段结构相同：
    ts, feature, model, prompt_tokens, completion_tokens, total_tokens,
    latency_ms, ok, error

价格单位：元 / 百万 token（2026-12-23 查）：
- DeepSeek-V3：硅基流动文档「批量推理」价格表实时推理列（输入 ¥2 / 输出 ¥8）
  https://docs.siliconflow.cn/cn/userguide/guides/batch
- Qwen2.5-7B-Instruct：硅基流动模型页 $0.05 / $0.05（约 ¥0.36，按 7.2 折算）
  https://www.siliconflow.com/models/qwen2-5-7b-instruct
价格会变，以官网实际计费为准。未登记价格的模型只统计 token，费用列输出 "-"。
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

DEFAULT_LOG = Path(__file__).resolve().parents[1] / "logs" / "llm_calls.jsonl"

PRICE: dict[str, dict[str, float]] = {
    "deepseek-ai/DeepSeek-V3": {"in": 2.0, "out": 8.0},
    "Qwen/Qwen2.5-7B-Instruct": {"in": 0.36, "out": 0.36},
}


def load_records(path: Path) -> tuple[list[dict], int]:
    """读 jsonl；空行跳过，坏行计数后跳过，缺文件返回空列表。"""
    records: list[dict] = []
    bad = 0
    if not path.exists():
        return records, bad
    # utf-8-sig：兼容带 BOM 的文件（Windows 记事本/PowerShell 5 常带 BOM）
    for line in path.read_text(encoding="utf-8-sig").splitlines():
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


def _cost(model: str | None, prompt_tokens: int, completion_tokens: int) -> float | None:
    price = PRICE.get(model or "")
    if not price:
        return None
    return prompt_tokens / 1e6 * price["in"] + completion_tokens / 1e6 * price["out"]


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
        cost = _cost(rec.get("model"), prompt, completion)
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


def build_report(path: Path) -> str:
    records, bad = load_records(path)
    parts = [f"# LLM 成本报表\n", f"日志：`{path}`；有效记录 {len(records)} 条；坏行 {bad} 条。\n"]
    if not records:
        parts.append("没有可汇总的记录（先跑一次带 LLM 的请求，或检查 --log 路径）。")
        return "\n".join(parts)
    parts.append("\n## 按 feature\n")
    parts.append(render_table(summarize(records, "feature"), "feature"))
    parts.append("\n## 按 model\n")
    parts.append(render_table(summarize(records, "model"), "model"))
    total_cost = 0.0
    priced = False
    for rec in records:
        c = _cost(rec.get("model"), int(rec.get("prompt_tokens") or 0),
                  int(rec.get("completion_tokens") or 0))
        if c is not None:
            total_cost += c
            priced = True
    parts.append("\n## 合计\n")
    parts.append(f"- 总调用 {len(records)} 次，失败 {sum(1 for r in records if not r.get('ok', True))} 次")
    parts.append(f"- 费用合计：{'%.6f 元' % total_cost if priced else '未登记价格的模型不计算'}")
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM 调用成本报表")
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="llm_calls.jsonl 路径")
    parser.add_argument("--out", default="", help="可选：把 Markdown 报表写到这个文件")
    args = parser.parse_args(argv)
    report = build_report(Path(args.log))
    print(report)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
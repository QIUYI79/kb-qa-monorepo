"""Render trace spans as a text or HTML waterfall (stdlib only)."""
from __future__ import annotations

import html
import json
from datetime import datetime
from typing import Any

from agent_runtime.observability import trace_summary


def _parse_ms(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts).timestamp() * 1000
    except (TypeError, ValueError):
        return 0.0


def _offsets(spans: list[dict[str, Any]]) -> tuple[float, float]:
    starts = [_parse_ms(s.get("started_at") or "") for s in spans]
    base = min(starts) if starts else 0.0
    end = max(
        (_parse_ms(s.get("started_at") or "") + float(s.get("duration_ms") or 0))
        for s in spans
    ) if spans else 0.0
    return base, max(1.0, end - base)


def _depths(spans: list[dict[str, Any]]) -> dict[str, int]:
    by_id = {s.get("span_id"): s for s in spans}
    memo: dict[str, int] = {}

    def depth(span_id: str | None, guard: int = 0) -> int:
        if not span_id or span_id not in by_id or guard > 50:
            return 0
        if span_id in memo:
            return memo[span_id]
        parent = by_id[span_id].get("parent_id")
        d = 0 if not parent else min(12, depth(parent, guard + 1) + 1)
        memo[span_id] = d
        return d

    return {s.get("span_id") or f"_{i}": depth(s.get("span_id"))
            for i, s in enumerate(spans)}


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def format_text(spans: list[dict[str, Any]], *, full: bool = False) -> str:
    if not spans:
        return "（没有找到 trace 记录）"
    base, total = _offsets(spans)
    summary = trace_summary(spans)
    lines = [
        f"trace_id={spans[0].get('trace_id')} | spans={summary['spans']} "
        f"| total={summary['total_ms']}ms | errors={summary['errors']} "
        f"| llm_calls={summary['llm_calls']} | tokens={summary['total_tokens']} "
        f"| tools={summary['tools']}",
    ]
    slow = summary.get("slowest") or {}
    if slow:
        lines.append(f"最慢 span：{slow.get('name')} ({slow.get('component')}) {slow.get('duration_ms')}ms")
    errors = [s for s in spans if s.get("status") == "error"]
    if errors:
        lines.append("错误 span：" + ", ".join(
            f"{s.get('name')}: {(s.get('error') or '')[:120]}" for s in errors))
    lines.append("-" * 100)
    for s in spans:
        start = _parse_ms(s.get("started_at") or "")
        offset = max(0.0, start - base)
        dur = float(s.get("duration_ms") or 0)
        flag = "ERR" if s.get("status") == "error" else "OK "
        lines.append(
            f"+{offset:7.1f}ms  {dur:8.1f}ms  {flag}  "
            f"[{s.get('component')}/{s.get('kind')}] {s.get('name')}  "
            f"session={s.get('session_id')} user={s.get('user_id')}"
        )
        if s.get("error"):
            lines.append(f"          error: {s.get('error')}")
        if full:
            lines.append("          input: " + _as_text(s.get("input")).replace("\n", "\n            "))
            lines.append("          output: " + _as_text(s.get("output")).replace("\n", "\n            "))
    return "\n".join(lines)


def _span_html_detail(span: dict[str, Any]) -> str:
    status = span.get("status")
    cls = "err" if status == "error" else "ok"
    depth = span.get("_depth", 0)
    left = max(0.0, min(100.0, span.get("_left", 0.0)))
    width = max(0.6, min(100.0 - left, span.get("_width", 0.6)))
    detail = []
    if span.get("error"):
        detail.append(f"<div class='errmsg'>ERROR: {html.escape(str(span['error']))}</div>")
    for label, key in (("input", "input"), ("output", "output"), ("attrs", "attrs")):
        value = _as_text(span.get(key))
        if value:
            detail.append(
                f"<details><summary>{label}</summary><pre>{html.escape(value)}</pre></details>"
            )
    return (
        f"<div class='row' style='padding-left:{depth * 18}px'>"
        f"<div class='meta'><span class='badge {cls}'>{html.escape(str(status))}</span>"
        f"<span class='name'>{html.escape(str(span.get('name')))}</span>"
        f"<span class='comp'>{html.escape(str(span.get('component')))}/{html.escape(str(span.get('kind')))}</span>"
        f"<span class='dur'>{float(span.get('duration_ms') or 0):.1f} ms</span></div>"
        f"<div class='bar'><div class='fill {cls}' style='left:{left:.2f}%;width:{width:.2f}%'></div></div>"
        f"<div class='details'>{''.join(detail)}</div>"
        f"</div>"
    )


def render_trace_html(spans: list[dict[str, Any]], *, title: str = "Trace waterfall") -> str:
    if not spans:
        return "<!doctype html><meta charset='utf-8'><h1>没有找到 trace</h1>"
    base, total = _offsets(spans)
    depths = _depths(spans)
    prepared = []
    for i, s in enumerate(spans):
        start = _parse_ms(s.get("started_at") or "")
        left = max(0.0, (start - base) / total * 100.0)
        width = max(0.6, float(s.get("duration_ms") or 0) / total * 100.0)
        item = dict(s)
        item["_depth"] = depths.get(s.get("span_id") or f"_{i}", 0)
        item["_left"] = min(left, 99.4)
        item["_width"] = width
        prepared.append(item)
    summary = trace_summary(spans)
    slow = summary.get("slowest") or {}
    cards = (
        f"<div class='cards'>"
        f"<div><b>{summary['spans']}</b><span>spans</span></div>"
        f"<div><b>{summary['total_ms']:.1f} ms</b><span>total</span></div>"
        f"<div><b>{summary['errors']}</b><span>errors</span></div>"
        f"<div><b>{summary['llm_calls']}</b><span>LLM calls</span></div>"
        f"<div><b>{summary['total_tokens']}</b><span>tokens</span></div>"
        f"<div><b>{summary['tools']}</b><span>tool calls</span></div>"
        f"</div>"
    )
    slow_line = (
        f"<p class='slow'>最慢 span：<b>{html.escape(str(slow.get('name')))}</b>"
        f"（{html.escape(str(slow.get('component')))}）{slow.get('duration_ms')} ms</p>"
        if slow else ""
    )
    rows_html = "".join(_span_html_detail(s) for s in prepared)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; margin: 24px; color: #1f2937; background: #f8fafc; }}
h1 {{ font-size: 20px; margin: 0 0 8px; }}
.sub {{ color: #64748b; font-size: 12px; margin-bottom: 16px; }}
.cards {{ display: flex; gap: 12px; flex-wrap: wrap; margin: 12px 0; }}
.cards div {{ background: white; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 14px; min-width: 90px; }}
.cards b {{ display: block; font-size: 18px; }}
.cards span {{ color: #64748b; font-size: 11px; }}
.slow {{ font-size: 13px; color: #334155; }}
.row {{ background: white; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 10px; margin: 6px 0; }}
.meta {{ display: flex; gap: 8px; align-items: center; font-size: 12px; }}
.badge {{ border-radius: 4px; padding: 1px 6px; font-size: 11px; color: white; }}
.badge.ok {{ background: #16a34a; }}
.badge.err {{ background: #dc2626; }}
.name {{ font-weight: 600; }}
.comp {{ color: #64748b; }}
.dur {{ margin-left: auto; font-variant-numeric: tabular-nums; font-weight: 600; }}
.bar {{ height: 10px; background: #eef2f7; border-radius: 4px; position: relative; margin: 6px 0 2px; }}
.fill {{ position: absolute; top: 0; bottom: 0; border-radius: 4px; }}
.fill.ok {{ background: #60a5fa; }}
.fill.err {{ background: #f87171; }}
.details {{ font-size: 11px; color: #334155; }}
details {{ margin-top: 4px; }}
pre {{ white-space: pre-wrap; word-break: break-word; background: #f1f5f9; padding: 8px; border-radius: 6px; max-height: 360px; overflow: auto; }}
.errmsg {{ color: #b91c1c; margin-top: 4px; }}
</style></head><body>
<h1>{html.escape(title)}</h1>
<div class="sub">trace_id: {html.escape(str(spans[0].get('trace_id')))} · 时间条按 span 起止时间绘制，点击 details 看完整输入输出</div>
{cards}{slow_line}
{rows_html}
</body></html>"""
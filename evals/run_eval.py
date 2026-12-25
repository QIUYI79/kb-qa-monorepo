#!/usr/bin/env python3
"""End-to-end regression evaluation for interview_agent.

One command runs the frozen 45-case set against /agent/chat, collects:
- task completion rate (deterministic rubric in evals/rubric.py)
- response time p50 / p95 / avg
- token and cost per task from llm_calls.jsonl (trace_id matched)
- full-chain trace spans + failure archive
- optional before/after comparison with --baseline

Usage (from repo root):
    .venv/Scripts/python.exe evals/run_eval.py --label baseline
    .venv/Scripts/python.exe evals/run_eval.py --label prompt-strict \
        --baseline evals/runs/baseline/metrics.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_runtime.costs import estimate_cost  # noqa: E402
from agent_runtime.observability import new_trace_id, trace_summary  # noqa: E402
from evals.rubric import (  # noqa: E402
    KEYWORD_COVERAGE_THRESHOLD,
    NEXT_ACTION,
    grade_case,
    load_meta,
    verify_frozen_dataset,
)

DEFAULT_DATASET = ROOT / "evals" / "datasets" / "agent_rag_v1.jsonl"
DEFAULT_RUNS = ROOT / "evals" / "runs"
DEFAULT_TRACE_LOG = ROOT / "logs" / "traces.jsonl"
DEFAULT_LLM_LOG = ROOT / "logs" / "llm_calls.jsonl"


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
    return round(ordered[idx], 1)


def _read_new_jsonl(path: Path, offset: int) -> tuple[list[dict], int]:
    if not path.exists():
        return [], offset
    with path.open("rb") as fh:
        fh.seek(offset)
        chunk = fh.read()
        new_offset = fh.tell()
    records: list[dict] = []
    for line in chunk.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records, new_offset


def _login(kb_base: str, username: str, password: str, timeout: float) -> str:
    resp = httpx.post(
        f"{kb_base.rstrip('/')}/api/auth/login",
        json={"username": username, "password": password},
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"登录失败 HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError(f"登录响应缺 access_token: {data}")
    return str(token)


def _spans_for(spans: list[dict], trace_id: str) -> list[dict]:
    return [s for s in spans if s.get("trace_id") == trace_id]


def _llm_for(records: list[dict], trace_id: str) -> list[dict]:
    return [r for r in records if r.get("trace_id") == trace_id]


def _usage_for(
    trace_id: str,
    spans: list[dict],
    llm_records: list[dict],
) -> dict[str, Any]:
    llm_spans = [s for s in _spans_for(spans, trace_id) if s.get("kind") == "llm"]
    recs = _llm_for(llm_records, trace_id)
    if recs:
        model = next((r.get("model") for r in recs if r.get("model")), "")
        prompt = sum(int(r.get("prompt_tokens") or 0) for r in recs)
        completion = sum(int(r.get("completion_tokens") or 0) for r in recs)
        total = sum(int(r.get("total_tokens") or 0) for r in recs)
        cost = sum(
            (estimate_cost(r.get("model"), int(r.get("prompt_tokens") or 0),
                           int(r.get("completion_tokens") or 0)) or 0.0)
            for r in recs
        )
        failed = sum(1 for r in recs if not r.get("ok", True))
        return {
            "llm_calls": len(recs),
            "llm_failed": failed,
            "model": model,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
            "cost_yuan": round(cost, 6),
            "usage_source": "llm_calls.jsonl",
        }
    prompt = sum(int((s.get("attrs") or {}).get("prompt_tokens") or 0) for s in llm_spans)
    completion = sum(int((s.get("attrs") or {}).get("completion_tokens") or 0) for s in llm_spans)
    models = [(s.get("attrs") or {}).get("model") for s in llm_spans]
    model = next((m for m in models if m), "")
    cost = sum(
        (estimate_cost((s.get("attrs") or {}).get("model"),
                       int((s.get("attrs") or {}).get("prompt_tokens") or 0),
                       int((s.get("attrs") or {}).get("completion_tokens") or 0)) or 0.0)
        for s in llm_spans
    )
    return {
        "llm_calls": len(llm_spans),
        "llm_failed": sum(1 for s in llm_spans if s.get("status") == "error"),
        "model": model,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "cost_yuan": round(cost, 6),
        "usage_source": "traces.jsonl",
    }


def _request_one(
    client: httpx.Client,
    case: dict,
    *,
    base_url: str,
    jwt: str,
    mode: str,
    top_k: int,
    label: str,
    user_id: str,
    timeout: float,
) -> tuple[dict, str, float]:
    trace_id = new_trace_id()
    session_id = f"eval-{label}-{case['id']}"
    headers = {
        "X-Trace-Id": trace_id,
        "X-Session-Id": session_id,
        "X-User-Id": user_id,
    }
    body = {
        "question": case["question"],
        "jwt_token": jwt,
        "top_k": top_k,
        "mode": mode,
        "session_id": session_id,
        "user_id": user_id,
    }
    t0 = time.perf_counter()
    status = 0
    data: dict[str, Any] = {}
    err: str | None = None
    try:
        resp = client.post(f"{base_url.rstrip('/')}/agent/chat",
                           json=body, headers=headers, timeout=timeout)
        status = resp.status_code
        if status == 200:
            data = resp.json()
        else:
            err = resp.text[:500]
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    row = {
        "status": status,
        "error": err,
        "answer": data.get("answer", ""),
        "citations": data.get("citations", []),
        "bad_citations": data.get("bad_citations", []),
        "refused": bool(data.get("refused", False)),
        "route": data.get("route", ""),
        "attempts": data.get("attempts", 0),
        "sources": data.get("sources", []),
        "trace": data.get("trace", []),
        "response_trace_id": data.get("trace_id", ""),
    }
    return row, trace_id, latency_ms


def _summarize(rows: list[dict]) -> dict[str, Any]:
    total = len(rows)
    passed = sum(1 for r in rows if r["passed"])
    answer_rows = [r for r in rows if r["expect"] == "answer"]
    refuse_rows = [r for r in rows if r["expect"] == "refuse"]

    def rate(part: int, whole: int) -> float:
        return round(part / whole * 100, 1) if whole else 0.0

    by_category: dict[str, dict] = {}
    for cat in sorted({r["category"] for r in rows}):
        subset = [r for r in rows if r["category"] == cat]
        by_category[cat] = {
            "total": len(subset),
            "passed": sum(1 for r in subset if r["passed"]),
            "completion_rate": rate(sum(1 for r in subset if r["passed"]), len(subset)),
        }
    latencies = [float(r["latency_ms"]) for r in rows if r["status"] == 200]
    all_lat = [float(r["latency_ms"]) for r in rows]
    tokens = [int(r["total_tokens"]) for r in rows]
    costs = [float(r["cost_yuan"]) for r in rows]
    failures = Counter(r["failure_type"] for r in rows if not r["passed"])
    refusal_ok = sum(
        1 for r in refuse_rows
        if r["passed"]
    )
    false_ref = sum(
        1 for r in answer_rows if r["refused_flag"] or r["semantic_refusal"]
    )
    answered = [r for r in rows if r["status"] == 200 and not (r["refused_flag"] or r["semantic_refusal"])]
    citation_ok = sum(1 for r in answered if not r["bad_citations"] and r["citations"])
    return {
        "total": total,
        "passed": passed,
        "completion_rate": rate(passed, total),
        "by_category": by_category,
        "refusal_accuracy": rate(refusal_ok, len(refuse_rows)),
        "false_refusal_rate": rate(false_ref, len(answer_rows)),
        "citation_valid_rate": rate(citation_ok, len(answered)),
        "keyword_coverage_avg": round(
            statistics.fmean(r["keyword_coverage"] for r in answer_rows), 3
        ) if answer_rows else 0.0,
        "latency_avg_ms": round(statistics.fmean(latencies), 1) if latencies else 0.0,
        "latency_p50_ms": pct(latencies, 0.5),
        "latency_p95_ms": pct(latencies, 0.95),
        "latency_max_ms": round(max(all_lat), 1) if all_lat else 0.0,
        "prompt_tokens": sum(int(r["prompt_tokens"]) for r in rows),
        "completion_tokens": sum(int(r["completion_tokens"]) for r in rows),
        "total_tokens": sum(tokens),
        "cost_yuan": round(sum(costs), 6),
        "avg_tokens_per_task": round(statistics.fmean(tokens), 1) if tokens else 0.0,
        "avg_cost_per_task": round(statistics.fmean(costs), 6) if costs else 0.0,
        "llm_calls": sum(int(r["llm_calls"]) for r in rows),
        "avg_llm_calls": round(statistics.fmean(r["llm_calls"] for r in rows), 2) if rows else 0.0,
        "avg_spans": round(statistics.fmean(r["trace_spans"] for r in rows), 2) if rows else 0.0,
        "bad_cases": total - passed,
        "failure_types": dict(failures.most_common()),
        "threshold_keyword_coverage": KEYWORD_COVERAGE_THRESHOLD,
    }


def generate_trace_htmls(span_rows: list[dict], out_dir: Path) -> None:
    """Write one HTML waterfall for the slowest row and each failed row (max 8)."""
    try:
        from evals.trace_view import render_trace_html
    except Exception:  # noqa: BLE001
        return
    rows = sorted(span_rows, key=lambda r: float(r.get("latency_ms") or 0), reverse=True)
    chosen = []
    slowest = rows[0] if rows else None
    if slowest:
        chosen.append(slowest)
    for row in rows:
        if not row.get("passed") and row not in chosen and len(chosen) < 8:
            chosen.append(row)
    traces_dir = out_dir / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    for row in chosen:
        spans = row.get("spans") or []
        if not spans:
            continue
        html = render_trace_html(
            spans,
            title=f"{row['id']} · {row['failure_type'] or 'PASS'} · {row['latency_ms']}ms",
        )
        (traces_dir / f"{row['id']}_{row['trace_id']}.html").write_text(html, encoding="utf-8")


def _render_report(
    label: str,
    rows: list[dict],
    metrics: dict,
    meta: dict,
    dataset: Path,
) -> str:
    bad = [r for r in rows if not r["passed"]]
    lines = [
        f"# 第五章评测报告 · {label}",
        "",
        f"- 数据集：`{dataset.name}`（{meta.get('count')} 题，sha256 `{meta.get('sha256')[:16]}…`，frozen={meta.get('frozen')}）",
        f"- 模式：`mode={rows[0].get('mode', 'qa') if rows else 'qa'}`，top_k={rows[0].get('top_k', 3) if rows else 3}",
        f"- 生成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}",
        "",
        "## 三项核心指标",
        "",
        "| 指标 | 数值 |",
        "|---|---:|",
        f"| 任务完成率 | {metrics['completion_rate']}%（{metrics['passed']}/{metrics['total']}） |",
        f"| 响应时间 avg / p50 / p95 / max (ms) | {metrics['latency_avg_ms']} / {metrics['latency_p50_ms']} / {metrics['latency_p95_ms']} / {metrics['latency_max_ms']} |",
        f"| 平均 token / 任务 | {metrics['avg_tokens_per_task']} |",
        f"| 平均费用 / 任务（元） | {metrics['avg_cost_per_task']:.6f} |",
        f"| 总费用（元） | {metrics['cost_yuan']:.6f} |",
        f"| 平均 LLM 调用次数 / 任务 | {metrics['avg_llm_calls']}（总 {metrics['llm_calls']}） |",
        f"| 平均 span 数 / 任务 | {metrics['avg_spans']} |",
        "",
        "## 分类别完成率",
        "",
        "| 类别 | 通过/总数 | 完成率 |",
        "|---|---:|---:|",
    ]
    for cat, stat in metrics["by_category"].items():
        lines.append(f"| {cat} | {stat['passed']}/{stat['total']} | {stat['completion_rate']}% |")
    lines += [
        "",
        "## 质量细分",
        "",
        f"- 拒答准确率：{metrics['refusal_accuracy']}%",
        f"- 误拒率（应答题被拒）：{metrics['false_refusal_rate']}%",
        f"- 引用合法率（非拒答且回答非空）：{metrics['citation_valid_rate']}%",
        f"- 答案关键词覆盖率均值：{metrics['keyword_coverage_avg']}（阈值 {metrics['threshold_keyword_coverage']}）",
        f"- 失败分类：`{metrics['failure_types'] or '{}'}`",
        "",
        "## bad case 列表",
        "",
    ]
    if not bad:
        lines.append("无。")
    else:
        lines += [
            "| id | 类别 | 期望 | 失败分类 | 关键信息 | 下一步 |",
            "|---|---|---|---|---|---|",
        ]
        for r in bad:
            hint = ""
            if r["failure_type"] in ("format_error",):
                hint = f"citations={r['citations']} bad={r['bad_citations']}"
            elif r["failure_type"] == "answer_mismatch":
                hint = f"kw {r['keyword_hits']}/{r['keyword_total']}，q={r['question'][:24]}"
            elif r["failure_type"] in ("retrieval_miss", "false_refusal", "wrong_tool", "missing_step"):
                hint = f"route={r['route']} tools={r['trace_facts']['tools']} errors={r['trace_facts']['errors']}"
            else:
                hint = (r.get("error") or "")[:80]
            lines.append(
                f"| {r['id']} | {r['category']} | {r['expect']} | "
                f"{r['failure_type']} | {hint} | {NEXT_ACTION.get(r['failure_type'], '')} |"
            )
    lines += [
        "",
        "## 最慢 5 题",
        "",
        "| id | 延迟 ms | route | 失败分类 |",
        "|---|---:|---|---|",
    ]
    for r in sorted(rows, key=lambda x: float(x["latency_ms"]), reverse=True)[:5]:
        lines.append(f"| {r['id']} | {r['latency_ms']} | {r['route']} | {r['failure_type'] or 'PASS'} |")
    lines += ["", "> 评分口径见 `evals/README.md`；原始 trace 在 `logs/traces.jsonl`，成本记录在 `logs/llm_calls.jsonl`。"]
    return "\n".join(lines) + "\n"


def _load_baseline(path_arg: str) -> dict:
    p = Path(path_arg)
    if p.is_dir():
        p = p / "metrics.json"
    elif not p.exists() and (p / "metrics.json").exists():
        p = p / "metrics.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    return {"path": str(p), "metrics": data["metrics"], "rows": data.get("rows", [])}


def _write_compare(out_dir: Path, baseline: dict, metrics: dict, rows: list[dict], label: str) -> str:
    base_m = baseline["metrics"]
    base_rows = {r["id"]: r for r in baseline["rows"]}
    keys = [
        ("completion_rate", "任务完成率", "%", 1),
        ("refusal_accuracy", "拒答准确率", "%", 1),
        ("false_refusal_rate", "误拒率", "%", 1),
        ("citation_valid_rate", "引用合法率", "%", 1),
        ("keyword_coverage_avg", "关键词覆盖率", "", 3),
        ("latency_avg_ms", "平均延迟", "ms", 1),
        ("latency_p95_ms", "P95 延迟", "ms", 1),
        ("avg_tokens_per_task", "平均 token/题", "", 1),
        ("avg_cost_per_task", "平均费用/题", "元", 6),
        ("llm_calls", "LLM 调用总数", "", 0),
    ]
    lines = [
        f"# 回归对比 · baseline → {label}",
        "",
        f"- baseline：`{baseline['path']}`",
        "",
        "| 指标 | baseline | 当前 | delta |",
        "|---|---:|---:|---:|",
    ]
    for key, name, unit, nd in keys:
        b = base_m.get(key, 0)
        c = metrics.get(key, 0)
        delta = c - b
        if key == "false_refusal_rate" or key in ("latency_avg_ms", "latency_p95_ms", "avg_tokens_per_task", "avg_cost_per_task", "llm_calls"):
            direction = "下降" if delta < 0 else ("上升" if delta > 0 else "持平")
        else:
            direction = "提升" if delta > 0 else ("下降" if delta < 0 else "持平")
        lines.append(
            f"| {name} | {b:.{nd}f}{unit} | {c:.{nd}f}{unit} | {delta:+.{nd}f}{unit}（{direction}） |"
        )
    fixed, broken, still_fail, still_pass = [], [], [], []
    for r in rows:
        before = base_rows.get(r["id"])
        if before is None:
            continue
        if not before["passed"] and r["passed"]:
            fixed.append(r["id"])
        elif before["passed"] and not r["passed"]:
            broken.append(r["id"])
        elif not before["passed"] and not r["passed"]:
            still_fail.append(r["id"])
        else:
            still_pass.append(r["id"])
    lines += [
        "",
        "## 逐题变化",
        "",
        f"- 修复（fail→pass）：{len(fixed)} 题 {fixed or ''}",
        f"- 变差（pass→fail）：{len(broken)} 题 {broken or ''}",
        f"- 仍失败：{len(still_fail)} 题 {still_fail or ''}",
        f"- 仍通过：{len(still_pass)} 题",
    ]
    if broken:
        lines += ["", "### 变差明细", "", "| id | baseline | 当前 | 当前失败分类 |", "|---|---|---|---|"]
        for cid in broken:
            cur = next(r for r in rows if r["id"] == cid)
            lines.append(f"| {cid} | PASS | FAIL | {cur['failure_type']} |")
    text = "\n".join(lines) + "\n"
    (out_dir / "compare.md").write_text(text, encoding="utf-8")
    payload = {
        "baseline_path": baseline["path"],
        "label": label,
        "metric_deltas": {
            k: round(metrics.get(k, 0) - base_m.get(k, 0), 6) for k, *_ in keys
        },
        "fixed": fixed,
        "broken": broken,
        "still_fail": still_fail,
        "still_pass": len(still_pass),
    }
    (out_dir / "compare.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="interview_agent 固定任务集评测")
    ap.add_argument("--base-url", default=os.getenv("INTERVIEW_AGENT_BASE_URL", "http://127.0.0.1:8001"))
    ap.add_argument("--kb-qa-base", default=os.getenv("KB_QA_BASE_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--jwt", default=os.getenv("EVAL_JWT") or os.getenv("KB_QA_TOKEN"))
    ap.add_argument("--username", default="alice")
    ap.add_argument("--password", default="123456")
    ap.add_argument("--dataset", default=str(DEFAULT_DATASET))
    ap.add_argument("--label", default="baseline")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--mode", default="qa", choices=["qa", "mock"])
    ap.add_argument("--top-k", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--delay", type=float, default=0.0)
    ap.add_argument("--user-id", default="eval_user")
    ap.add_argument("--baseline", default="")
    ap.add_argument("--trace-log", default=os.getenv("TRACE_LOG", str(DEFAULT_TRACE_LOG)))
    ap.add_argument("--llm-log", default=os.getenv("LLM_CALL_LOG", str(DEFAULT_LLM_LOG)))
    ap.add_argument("--no-html", action="store_true")
    args = ap.parse_args(argv)

    dataset_path = Path(args.dataset)
    cases = verify_frozen_dataset(dataset_path)
    meta = load_meta(dataset_path)
    label = args.label
    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_RUNS / label
    out_dir.mkdir(parents=True, exist_ok=True)
    trace_log = Path(args.trace_log)
    llm_log = Path(args.llm_log)
    trace_offset = trace_log.stat().st_size if trace_log.exists() else 0
    llm_offset = llm_log.stat().st_size if llm_log.exists() else 0

    jwt = args.jwt
    if not jwt:
        jwt = _login(args.kb_qa_base, args.username, args.password, args.timeout)

    rows: list[dict] = []
    with httpx.Client(timeout=args.timeout) as client:
        for idx, case in enumerate(cases, start=1):
            resp, trace_id, latency_ms = _request_one(
                client, case,
                base_url=args.base_url, jwt=jwt, mode=args.mode,
                top_k=args.top_k, label=label, user_id=args.user_id,
                timeout=args.timeout,
            )
            time.sleep(args.delay)
            new_spans, trace_offset = _read_new_jsonl(trace_log, trace_offset)
            new_llm, llm_offset = _read_new_jsonl(llm_log, llm_offset)
            spans = _spans_for(new_spans, trace_id)
            usage = _usage_for(trace_id, new_spans, new_llm)
            graded = grade_case(case, resp)
            ts = trace_summary(spans)
            row = {
                "id": case["id"],
                "category": case["category"],
                "question": case["question"],
                "expect": case["expect"],
                "must_contain_keywords": case.get("must_contain_keywords", []),
                "mode": args.mode,
                "top_k": args.top_k,
                "status": resp["status"],
                "error": resp.get("error"),
                "latency_ms": latency_ms,
                "answer": resp["answer"],
                "answer_preview": (resp["answer"] or "")[:160].replace("\n", " "),
                "citations": resp["citations"],
                "bad_citations": resp["bad_citations"],
                "refused_flag": bool(resp["refused"]),
                "semantic_refusal": graded["semantic_refusal"],
                "route": resp["route"],
                "attempts": resp["attempts"],
                "trace_id": trace_id,
                "response_trace_id": resp.get("response_trace_id") or "",
                "llm_calls": usage["llm_calls"],
                "llm_failed": usage.get("llm_failed", 0),
                "model": usage.get("model", ""),
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "total_tokens": usage["total_tokens"],
                "cost_yuan": usage["cost_yuan"],
                "usage_source": usage.get("usage_source", ""),
                "trace_spans": ts["spans"],
                "trace_errors": ts["errors"],
                "trace_slowest": ts.get("slowest"),
                "passed": graded["passed"],
                "failure_type": graded["failure_type"],
                "next_action": graded["next_action"],
                "keyword_hits": graded["keyword_hits"],
                "keyword_total": graded["keyword_total"],
                "keyword_coverage": graded["keyword_coverage"],
                "trace_facts": graded["trace_facts"],
                "spans": spans,
            }
            rows.append(row)
            print(f"[{idx:02d}/{len(cases)}] {case['id']:<13} "
                  f"{'PASS' if row['passed'] else 'FAIL:' + row['failure_type']:<24} "
                  f"{latency_ms:>8.1f}ms {row['total_tokens']:>5}tok "
                  f"¥{row['cost_yuan']:.5f} {row['route']}")

    metrics = _summarize(rows)
    public_rows = [{k: v for k, v in r.items() if k != "spans"} for r in rows]
    (out_dir / "results.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in public_rows),
        encoding="utf-8",
    )
    (out_dir / "metrics.json").write_text(
        json.dumps({
            "label": label,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "dataset": {"path": str(dataset_path), **meta},
            "metrics": metrics,
            "rows": public_rows,
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = _render_report(label, rows, metrics, meta, dataset_path)
    (out_dir / "report.md").write_text(report, encoding="utf-8")

    bad_rows = [r for r in public_rows if not r["passed"]]
    (out_dir / "bad_cases.json").write_text(
        json.dumps(bad_rows, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    bad_md = [f"# bad case 归档 · {label}", "",
              f"失败 {len(bad_rows)} / {len(rows)} 题；分类：`{metrics['failure_types']}`", ""]
    for r in bad_rows:
        bad_md += [
            f"## {r['id']} · {r['category']} · {r['failure_type']}",
            f"- 问题：{r['question']}",
            f"- 期望：{r['expect']}；实际 route={r['route']}，refused_flag={r['refused_flag']}，"
            f"semantic_refusal={r['semantic_refusal']}，citations={r['citations']}，bad={r['bad_citations']}",
            f"- 关键词：{r['keyword_hits']}/{r['keyword_total']}（coverage={r['keyword_coverage']}）",
            f"- trace_id：`{r['trace_id']}`；spans={r['trace_spans']}，errors={r['trace_errors']}，"
            f"tools={r['trace_facts']['tools']}，retrieve_empty={r['trace_facts']['retrieve_empty']}",
            f"- 回答：{(r['answer'] or '')[:220]}",
            f"- 下一步：{r['next_action']}",
            "",
        ]
    (out_dir / "bad_cases.md").write_text("\n".join(bad_md) + "\n", encoding="utf-8")
    if not args.no_html:
        generate_trace_htmls(rows, out_dir)

    if args.baseline:
        baseline = _load_baseline(args.baseline)
        compare_text = _write_compare(out_dir, baseline, metrics, rows, label)
        print("\n" + compare_text)

    print("\n" + report)
    print(f"\n输出目录：{out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
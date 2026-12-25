#!/usr/bin/env python3
"""Inspect, render, and replay traces saved by observability.py / trace.py.

Examples:
    python evals/trace_cli.py list --limit 10
    python evals/trace_cli.py show --trace-id tr_xxx --full
    python evals/trace_cli.py html --trace-id tr_xxx --out evals/runs/baseline/traces/trace.html
    python evals/trace_cli.py replay --trace-id tr_xxx --kb-qa-base http://127.0.0.1:8000
    python evals/trace_cli.py replay --trace-id tr_xxx --llm-span sp_xxx
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_runtime.observability import (  # noqa: E402
    iter_spans,
    new_trace_id,
    read_trace,
    trace_summary,
)
from evals.trace_view import format_text, render_trace_html  # noqa: E402

DEFAULT_TRACE_LOG = ROOT / "logs" / "traces.jsonl"


def _groups(path: Path) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for rec in iter_spans(path):
        tid = rec.get("trace_id")
        if tid:
            groups.setdefault(str(tid), []).append(rec)
    return groups


def cmd_list(args: argparse.Namespace) -> int:
    groups = _groups(Path(args.trace_log))
    items = []
    for tid, spans in groups.items():
        summary = trace_summary(spans)
        first = min((s.get("started_at") or "" for s in spans), default="")
        items.append((first, tid, summary))
    items.sort(reverse=True)
    print(f"{'trace_id':<22} {'time':<25} {'spans':>5} {'total_ms':>9} {'errors':>6} {'llm':>4} {'tools':>5} {'tokens':>7}  slowest")
    for first, tid, summary in items[:args.limit]:
        slow = summary.get("slowest") or {}
        print(f"{tid:<22} {first[:25]:<25} {summary['spans']:>5} {summary['total_ms']:>9.1f} "
              f"{summary['errors']:>6} {summary['llm_calls']:>4} {summary['tools']:>5} "
              f"{summary['total_tokens']:>7}  {slow.get('name')} {slow.get('duration_ms')}ms")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    spans = read_trace(args.trace_id, args.trace_log)
    print(format_text(spans, full=args.full))
    return 0


def cmd_html(args: argparse.Namespace) -> int:
    spans = read_trace(args.trace_id, args.trace_log)
    if not spans:
        print(f"没有找到 trace: {args.trace_id}")
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_trace_html(spans, title=args.title or f"Trace {args.trace_id}"),
                   encoding="utf-8")
    print(f"已写出：{out}")
    return 0


def _find_span(spans: list[dict], name: str) -> dict | None:
    return next((s for s in spans if s.get("name") == name), None)


def _login(kb_base: str, username: str, password: str, timeout: float) -> str:
    resp = httpx.post(
        f"{kb_base.rstrip('/')}/api/auth/login",
        json={"username": username, "password": password}, timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"登录失败 HTTP {resp.status_code}: {resp.text[:200]}")
    return str(resp.json()["access_token"])


def cmd_replay(args: argparse.Namespace) -> int:
    spans = read_trace(args.trace_id, args.trace_log)
    if not spans:
        print(f"没有找到 trace: {args.trace_id}")
        return 1
    if args.llm_span:
        target = next((s for s in spans if s.get("span_id") == args.llm_span), None)
        if not target or target.get("kind") != "llm":
            print(f"没有找到 llm span: {args.llm_span}")
            return 1
        inp = target.get("input") or {}
        out = target.get("output") or {}
        messages = inp.get("messages")
        if not messages:
            print("llm span 没有保存 messages")
            return 1
        from agent_runtime.llm import ChatClient
        model = inp.get("model") or (target.get("attrs") or {}).get("model")
        feature = f"replay-{target.get('component') or 'llm'}"
        client = ChatClient(model=model, feature=feature)
        try:
            res = client.chat_result(messages, temperature=inp.get("temperature", 0.0))
        finally:
            client.close()
        original_text = str(out.get("content") or "")
        print(f"重放 LLM span {args.llm_span}（{target.get('name')} / {model}）")
        print("原始输出：", original_text[:1000])
        print("重放输出：", res.content[:1000])
        print(f"完全一致：{original_text == res.content}")
        print(f"重放耗时 ms：{res.latency_ms}  tokens：{res.usage}")
        return 0

    root = _find_span(spans, "agent.run")
    chat = _find_span(spans, "agent.chat")
    source = root or chat
    if not source:
        print("trace 中没有 agent.run / agent.chat，无法重放问题")
        return 1
    question = (source.get("input") or {}).get("question")
    original_answer = (root.get("output") or {}).get("answer", "") if root else ""
    if not question:
        print("span 输入里没有 question")
        return 1
    jwt = args.jwt or os.getenv("EVAL_JWT") or os.getenv("KB_QA_TOKEN")
    if not jwt:
        kb_base = args.kb_qa_base or os.getenv("KB_QA_BASE_URL", "http://127.0.0.1:8000")
        jwt = _login(kb_base, args.username, args.password, args.timeout)
    trace_id = new_trace_id()
    session_id = (source.get("input") or {}).get("session_id") or spans[0].get("session_id")
    user_id = (spans[0].get("user_id")) or "replay"
    mode = (source.get("input") or {}).get("mode") or "qa"
    top_k = (source.get("input") or {}).get("top_k", 3)
    body = {
        "question": question,
        "jwt_token": jwt,
        "top_k": int(top_k),
        "mode": mode,
        "session_id": f"replay-{trace_id}",
        "user_id": user_id or "replay",
    }
    headers = {"X-Trace-Id": trace_id, "X-Session-Id": body["session_id"],
               "X-User-Id": body["user_id"]}
    t0 = __import__("time").perf_counter()
    resp = httpx.post(f"{args.base_url.rstrip('/')}/agent/chat",
                      json=body, headers=headers, timeout=args.timeout)
    ms = (__import__("time").perf_counter() - t0) * 1000
    if resp.status_code != 200:
        print(f"重放失败 HTTP {resp.status_code}: {resp.text[:300]}")
        return 1
    data = resp.json()
    replayed = data.get("answer", "")
    print(f"原 trace：{args.trace_id}（session={session_id}, mode={mode}）")
    print(f"重放 trace：{trace_id}（{ms:.1f}ms）")
    print(f"问题：{question}")
    print("原始回答：", original_answer[:1000])
    print("重放回答：", replayed[:1000])
    print(f"回答一致：{original_answer == replayed}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({
            "original_trace_id": args.trace_id,
            "replay_trace_id": trace_id,
            "question": question,
            "original_answer": original_answer,
            "replayed_answer": replayed,
            "same": original_answer == replayed,
            "replay_latency_ms": round(ms, 1),
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写出：{out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="trace 查看 / HTML / 回放")
    ap.add_argument("--trace-log", default=os.getenv("TRACE_LOG", str(DEFAULT_TRACE_LOG)))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="列出 trace")
    p.add_argument("--trace-log", default=argparse.SUPPRESS)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="文本瀑布 + 输入输出")
    p.add_argument("--trace-log", default=argparse.SUPPRESS)
    p.add_argument("--trace-id", required=True)
    p.add_argument("--full", action="store_true")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("html", help="生成 HTML waterfall")
    p.add_argument("--trace-log", default=argparse.SUPPRESS)
    p.add_argument("--trace-id", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--title", default="")
    p.set_defaults(func=cmd_html)

    p = sub.add_parser("replay", help="按 trace 重放问题或 LLM 调用")
    p.add_argument("--trace-log", default=argparse.SUPPRESS)
    p.add_argument("--trace-id", required=True)
    p.add_argument("--llm-span", default="")
    p.add_argument("--base-url", default=os.getenv("INTERVIEW_AGENT_BASE_URL", "http://127.0.0.1:8001"))
    p.add_argument("--kb-qa-base", default=os.getenv("KB_QA_BASE_URL", "http://127.0.0.1:8000"))
    p.add_argument("--jwt", default=os.getenv("EVAL_JWT") or os.getenv("KB_QA_TOKEN"))
    p.add_argument("--username", default="alice")
    p.add_argument("--password", default="123456")
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_replay)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
"""Frozen grading rubric and failure taxonomy for the fixed eval set.

The rules here are versioned with ``evals/datasets/agent_rag_v1.meta.json``.
Once a dataset version is frozen, do not edit its questions or grading
keywords in place; add a new version instead.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

KEYWORD_COVERAGE_THRESHOLD = 0.6
VALID_EXPECT = ("answer", "refuse")

REFUSAL_PHRASES = (
    "资料中未提及",
    "资料中没有提及",
    "无法根据资料回答",
    "无法从给定资料回答",
    "无法根据给定资料回答",
    "未能获得可验证的依据",
    "未找到相关信息",
    "检索结果为空",
    "知识库未包含",
    "知识库中没有",
)

NEXT_ACTION = {
    "retrieval_miss": "查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits",
    "wrong_tool": "检查工具描述与决策 prompt；应答路径不应调用 refuse，缺检索应先 retrieve",
    "missing_step": "看 trace 里 ERROR / max_steps / no_progress；补工具容错、重试或步数上限",
    "format_error": "看答案引用编号是否越界/缺失；修 prompt 引用约束或 verifier 重试",
    "false_refusal": "检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值",
    "answer_mismatch": "答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答",
    "http_error": "先看服务日志/健康检查/超时配置，排除 5xx、422、连接失败",
}


def dataset_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_meta(dataset_path: str | Path) -> dict[str, Any]:
    p = Path(dataset_path)
    meta_path = p.parent / f"{p.stem}.meta.json"
    return json.loads(meta_path.read_text(encoding="utf-8"))


def verify_frozen_dataset(dataset_path: str | Path) -> list[dict[str, Any]]:
    p = Path(dataset_path)
    meta = load_meta(p)
    actual = dataset_sha256(p)
    if meta.get("sha256") != actual:
        raise ValueError(
            f"dataset hash mismatch: meta={meta.get('sha256')} actual={actual}"
        )
    cases = load_dataset(p)
    if meta.get("count") != len(cases):
        raise ValueError(f"dataset count mismatch: meta={meta.get('count')} actual={len(cases)}")
    return cases


def load_dataset(path: str | Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    p = Path(path)
    for lineno, line in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        for key in ("id", "category", "question", "expect"):
            if key not in item:
                raise ValueError(f"{p.name}:{lineno} missing {key}")
        if item["expect"] not in VALID_EXPECT:
            raise ValueError(f"{p.name}:{lineno} bad expect={item['expect']!r}")
        item.setdefault("must_contain_keywords", [])
        cases.append(item)
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("duplicate case id in dataset")
    return cases


def looks_like_refusal(answer: str) -> bool:
    text = (answer or "").strip().lower()
    if not text:
        return True
    head = text[:240]
    return any(phrase in head for phrase in REFUSAL_PHRASES)


def _keyword_stats(answer: str, keywords: list[str]) -> tuple[int, int, float]:
    text = (answer or "").lower()
    total = len(keywords)
    if total == 0:
        return 0, 0, 1.0
    hits = sum(1 for kw in keywords if kw.lower() in text)
    return hits, total, round(hits / total, 3)


def trace_facts(trace: list[dict] | None) -> dict[str, Any]:
    steps = [t for t in (trace or []) if isinstance(t, dict)]
    tool_steps = [t for t in steps if t.get("type") == "step"]
    tools = [t.get("tool") for t in tool_steps if t.get("tool")]
    errors = [
        t for t in steps
        if t.get("type") in ("error", "no_progress")
        or str(t.get("obs") or "").startswith("ERROR:")
    ]
    retrieve_calls = [t for t in tool_steps if t.get("tool") == "retrieve"]
    retrieve_empty = any(
        '"hits": []' in str(t.get("obs") or "").replace(" ", "")
        or '"hits":[]' in str(t.get("obs") or "").replace(" ", "")
        for t in retrieve_calls
    )
    return {
        "tools": tools,
        "errors": len(errors),
        "retrieve_calls": len(retrieve_calls),
        "retrieve_empty": retrieve_empty,
        "called_refuse": "refuse" in tools,
    }


def classify_failure(case: dict, resp: dict, derived: dict) -> str:
    """Map a failed case to the fixed taxonomy."""
    if resp.get("status") != 200:
        return "http_error"
    facts = derived["trace_facts"]
    expect = case["expect"]
    answer = resp.get("answer") or ""
    refused = bool(resp.get("refused")) or looks_like_refusal(answer)
    if expect == "refuse":
        if resp.get("bad_citations"):
            return "format_error"
        return "answer_mismatch"
    # expect == answer
    if facts["called_refuse"]:
        return "wrong_tool"
    if facts["errors"] > 0:
        return "missing_step"
    if refused:
        if not resp.get("sources") or facts["retrieve_empty"]:
            return "retrieval_miss"
        if facts["tools"] and "retrieve" not in facts["tools"]:
            return "wrong_tool"
        return "false_refusal"
    if resp.get("bad_citations") or not (resp.get("citations") or []):
        return "format_error"
    if not resp.get("sources") and facts["retrieve_empty"]:
        return "retrieval_miss"
    if derived["keyword_coverage"] < KEYWORD_COVERAGE_THRESHOLD:
        return "answer_mismatch"
    return "format_error"


def grade_case(case: dict, resp: dict) -> dict:
    """Grade one response. ``resp`` uses the /agent/chat shape + status/latency."""
    answer = resp.get("answer") or ""
    citations = list(resp.get("citations") or [])
    bad_citations = list(resp.get("bad_citations") or [])
    refused_flag = bool(resp.get("refused"))
    semantic_refusal = looks_like_refusal(answer)
    hits, total, coverage = _keyword_stats(answer, case.get("must_contain_keywords") or [])
    facts = trace_facts(resp.get("trace"))
    derived = {
        "keyword_hits": hits,
        "keyword_total": total,
        "keyword_coverage": coverage,
        "semantic_refusal": semantic_refusal,
        "refused_flag": refused_flag,
        "trace_facts": facts,
    }
    if resp.get("status") != 200:
        passed = False
    elif case["expect"] == "refuse":
        passed = (refused_flag or semantic_refusal) and not bad_citations
    else:
        passed = (
            not refused_flag
            and not semantic_refusal
            and not bad_citations
            and len(citations) > 0
            and coverage >= KEYWORD_COVERAGE_THRESHOLD
        )
    derived["passed"] = passed
    derived["failure_type"] = "" if passed else classify_failure(case, resp, derived)
    derived["next_action"] = NEXT_ACTION.get(derived["failure_type"], "")
    return derived
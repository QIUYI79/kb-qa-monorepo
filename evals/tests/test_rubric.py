"""Tests for the frozen dataset, grading rubric and failure taxonomy."""
from __future__ import annotations

import json

import pytest

from evals import rubric


def test_frozen_dataset_integrity():
    dataset = "evals/datasets/agent_rag_v1.jsonl"
    cases = rubric.verify_frozen_dataset(dataset)
    meta = rubric.load_meta(dataset)
    assert len(cases) == 45
    assert meta["count"] == 45
    assert meta["frozen"] is True
    assert meta["sha256"] == rubric.dataset_sha256(dataset)
    assert meta["categories"] == {"fact": 16, "multi": 8, "colloquial": 8, "refuse": 8, "boundary": 5}
    assert len({c["id"] for c in cases}) == 45
    assert all(c["expect"] in ("answer", "refuse") for c in cases)


def test_load_dataset_rejects_duplicates_and_bad_expect(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text(
        json.dumps({"id": "a", "category": "fact", "question": "q", "expect": "answer"}) + "\n"
        + json.dumps({"id": "a", "category": "fact", "question": "q2", "expect": "answer"}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate"):
        rubric.load_dataset(p)
    p.write_text(json.dumps({"id": "a", "category": "fact", "question": "q", "expect": "maybe"}) + "\n",
                 encoding="utf-8")
    with pytest.raises(ValueError, match="bad expect"):
        rubric.load_dataset(p)


def _resp(**over):
    base = {
        "status": 200,
        "answer": "CORS 是跨源资源共享机制",
        "citations": [1],
        "bad_citations": [],
        "refused": False,
        "sources": [1],
        "trace": [],
    }
    base.update(over)
    return base


def test_grade_answer_pass_and_keyword_failure():
    case = {"expect": "answer", "must_contain_keywords": ["跨源资源共享", "CORS"]}
    ok = rubric.grade_case(case, _resp())
    assert ok["passed"] is True
    assert ok["keyword_hits"] == 2 and ok["keyword_coverage"] == 1.0
    assert ok["failure_type"] == ""
    partial = rubric.grade_case(case, _resp(answer="CORS 允许跨域", citations=[1]))
    assert partial["passed"] is False
    assert partial["failure_type"] == "answer_mismatch"


def test_grade_refusal_pass_and_bad_citation():
    case = {"expect": "refuse", "must_contain_keywords": []}
    ok = rubric.grade_case(case, _resp(answer="资料中未提及", citations=[], sources=[],
                                       refused=True))
    assert ok["passed"] is True
    assert ok["failure_type"] == ""
    bad = rubric.grade_case(case, _resp(answer="资料中未提及", citations=[1], bad_citations=[1],
                                        sources=[]))
    assert bad["passed"] is False
    assert bad["failure_type"] == "format_error"


def test_failure_taxonomy_branches():
    base_case = {"expect": "answer", "must_contain_keywords": ["关键词"]}
    # HTTP error
    assert rubric.grade_case(base_case, _resp(status=500))["failure_type"] == "http_error"
    # wrong tool: called refuse on an answer case
    assert rubric.grade_case(base_case, _resp(trace=[{"type": "step", "tool": "refuse"}]))[
        "failure_type"] == "wrong_tool"
    # missing step: tool ERROR in trace
    err_trace = [{"type": "step", "tool": "retrieve", "obs": "ERROR: timeout"}]
    assert rubric.grade_case(base_case, _resp(trace=err_trace))["failure_type"] == "missing_step"
    # format error: no citations
    assert rubric.grade_case(base_case, _resp(citations=[], answer="关键词"))[
        "failure_type"] == "format_error"
    # false refusal: sources exist + retrieve done, still semantic refusal
    trace = [{"type": "step", "tool": "retrieve", "obs": '{"hits": [1]}'}]
    assert rubric.grade_case(base_case, _resp(answer="资料中未提及", refused=False, trace=trace))[
        "failure_type"] == "false_refusal"
    # retrieval miss: empty retrieval + no sources
    empty_trace = [{"type": "step", "tool": "retrieve", "obs": '{"hits": []}'}]
    assert rubric.grade_case(base_case, _resp(answer="资料中未提及", citations=[], sources=[],
                                              refused=True, trace=empty_trace))[
        "failure_type"] == "retrieval_miss"
    assert rubric.trace_facts(empty_trace)["retrieve_empty"] is True


def test_trace_facts_and_refusal_phrase():
    trace = [
        {"type": "step", "tool": "retrieve", "obs": '{"hits": [1]}'},
        {"type": "step", "tool": "refuse"},
        {"type": "error", "tool": "retrieve"},
    ]
    facts = rubric.trace_facts(trace)
    assert facts["tools"] == ["retrieve", "refuse"]
    assert facts["errors"] == 1
    assert facts["called_refuse"] is True
    assert rubric.looks_like_refusal("抱歉，资料中未提及该内容") is True
    assert rubric.looks_like_refusal("CORS 是跨源资源共享") is False
    assert rubric.looks_like_refusal("") is True
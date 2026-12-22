import asyncio

import pytest

from interview_agent.questions import (
    get_question,
    load_question_bank,
    make_question_tool,
    make_score_tool,
    pick_question,
    score_answer,
)


def test_question_bank_loads_and_ids_are_unique():
    bank = load_question_bank()
    assert len(bank) >= 10
    ids = [item["id"] for item in bank]
    assert len(ids) == len(set(ids))


def test_pick_question_filters_role_difficulty_and_excludes():
    backend = pick_question(role="backend")
    assert backend["role"] == "backend"

    hard = pick_question(role="ai_agent", difficulty="hard")
    assert hard["difficulty"] == "hard"
    assert hard["role"] == "ai_agent"

    first = pick_question(role="ai_agent")
    second = pick_question(role="ai_agent", exclude_ids=[first["id"]])
    assert second["id"] != first["id"]


def test_score_answer_full_and_partial():
    item = get_question("agent-runtime-001")
    full = (
        "首先 decide 决定调用 tool 还是 finish；其次工具超时会返回错误并记录 trace，"
        "最后 max_steps 耗尽则拒答。"
    )
    full_result = score_answer(full, item["id"])
    assert full_result["score"] == 100
    assert full_result["missing_points"] == []

    partial_result = score_answer("使用了 decide 和 tool。", item["id"])
    assert 0 < partial_result["score"] < 100
    assert "max_steps" in partial_result["missing_points"]
    assert partial_result["feedback"]


def test_score_answer_empty_and_unknown_id():
    assert score_answer("", "agent-runtime-001")["score"] == 0
    assert score_answer("", "agent-runtime-001")["missing_points"]
    with pytest.raises(KeyError):
        get_question("not-exist")


def test_score_answer_can_match_question_by_text():
    question = get_question("agent-runtime-001")["question"]
    result = score_answer("decide tool finish 超时 错误 max_steps trace", question=question)
    assert result["question_id"] == "agent-runtime-001"
    assert result["score"] > 0


def test_interview_tools_expose_question_and_score():
    question_tool = make_question_tool()
    result = asyncio.run(question_tool.fn(role="ai_agent"))
    assert result["found"] is True
    assert result["id"].startswith("agent-")

    score_tool = make_score_tool()
    score = asyncio.run(score_tool.fn(
        answer="首先 decide，然后 tool，超时错误，finish，max_steps，trace。",
        question_id="agent-runtime-001",
    ))
    assert score["score"] > 0
    assert "missing_points" in score
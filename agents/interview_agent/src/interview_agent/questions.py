"""Interview question bank, deterministic rubric scoring and runtime tools."""
import json
from functools import lru_cache
from pathlib import Path

from agent_runtime import Tool

_DATA_PATH = Path(__file__).resolve().parent / "data" / "questions.json"

_STRUCTURE_MARKERS = (
    "首先", "其次", "最后", "第一", "第二", "背景", "任务", "行动", "结果",
    "因为", "所以", "但是", "权衡", "总结",
)


@lru_cache(maxsize=1)
def load_question_bank() -> tuple[dict, ...]:
    with _DATA_PATH.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list) or not data:
        raise ValueError("面试题库为空或格式错误")
    for item in data:
        if not isinstance(item, dict) or "id" not in item or "question" not in item:
            raise ValueError("面试题库条目缺少 id/question")
    return tuple(data)


def _public_question(item: dict) -> dict:
    return {
        "id": item["id"],
        "role": item.get("role", ""),
        "role_label": item.get("role_label", ""),
        "topic": item.get("topic", ""),
        "difficulty": item.get("difficulty", ""),
        "question": item["question"],
    }


def get_question(question_id: str) -> dict:
    for item in load_question_bank():
        if item["id"] == question_id:
            return item
    raise KeyError(f"未知题目 id: {question_id}")


def pick_question(
    role: str = "",
    topic: str = "",
    difficulty: str = "",
    exclude_ids: list[str] | None = None,
) -> dict:
    bank = list(load_question_bank())
    candidates = bank
    if role.strip():
        needle = role.strip().lower()
        candidates = [
            q for q in candidates
            if needle in q.get("role", "").lower()
            or needle in q.get("role_label", "").lower()
        ] or candidates
    if topic.strip():
        needle = topic.strip().lower()
        candidates = [
            q for q in candidates if needle in q.get("topic", "").lower()
        ] or candidates
    if difficulty.strip():
        needle = difficulty.strip().lower()
        candidates = [
            q for q in candidates if q.get("difficulty", "").lower() == needle
        ] or candidates

    excluded = set(exclude_ids or [])
    available = [q for q in candidates if q["id"] not in excluded]
    chosen = available[0] if available else candidates[0]
    return _public_question(chosen)


def _normalize_question(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def find_question_by_text(question_text: str) -> dict:
    target = _normalize_question(question_text)
    if not target:
        raise KeyError("未提供题目内容或 question_id")
    for item in load_question_bank():
        current = _normalize_question(item["question"])
        if target == current or target in current or current in target:
            return item
    raise KeyError(f"题库中找不到对应题目: {question_text[:60]}")


def score_answer(answer: str, question_id: str = "",
                 question: str = "") -> dict:
    """Keyword/rubric baseline score (0-100), deterministic and testable."""
    if question_id:
        item = get_question(question_id)
        resolved_id = question_id
    else:
        item = find_question_by_text(question)
        resolved_id = item["id"]
    text = (answer or "").strip()
    key_points = list(item.get("key_points") or [])
    if not text:
        return {
            "question_id": resolved_id,
            "score": 0,
            "max_score": 100,
            "coverage": 0.0,
            "matched_points": [],
            "missing_points": key_points,
            "feedback": "答案为空，请先作答。",
        }

    lower = text.lower()
    matched = [point for point in key_points if point.lower() in lower]
    missing = [point for point in key_points if point not in matched]
    coverage = len(matched) / len(key_points) if key_points else 1.0

    structure_hits = sum(1 for marker in _STRUCTURE_MARKERS if marker in text)
    structure_score = 15 if structure_hits >= 2 else (8 if structure_hits == 1 else 0)
    length = len(text)
    length_score = 15 if 30 <= length <= 800 else (8 if 10 <= length < 30 else 4)

    score = round(70 * coverage + structure_score + length_score)
    score = max(0, min(100, score))
    feedback = (
        f"覆盖 {len(matched)}/{len(key_points)} 个关键要点；"
        + ("要点覆盖较完整。" if coverage >= 0.8 else "建议补充缺失的关键要点。")
    )
    if structure_hits == 0:
        feedback += " 回答结构可以更清晰，建议用分点或 STAR 结构。"

    return {
        "question_id": resolved_id,
        "score": score,
        "max_score": 100,
        "coverage": round(coverage, 2),
        "matched_points": matched,
        "missing_points": missing,
        "feedback": feedback,
    }


def make_question_tool() -> Tool:
    async def _run(role: str = "", topic: str = "", difficulty: str = "",
                   exclude_ids: list[str] | None = None) -> dict:
        return {"found": True, **pick_question(
            role=role, topic=topic, difficulty=difficulty, exclude_ids=exclude_ids
        )}

    return Tool(
        name="pick_question",
        description=(
            "从内置面试题库中按岗位 role（ai_agent/backend/testing/general）、"
            "主题 topic、难度 difficulty（easy/medium/hard）抽取一道面试题，"
            "可用 exclude_ids 排除已问过的题。用户要求出题、来一道题或开始模拟面试时使用。"
            "不要用于给回答打分。"
        ),
        schema={
            "type": "object",
            "properties": {
                "role": {"type": "string", "description": "ai_agent / backend / testing / general"},
                "topic": {"type": "string"},
                "difficulty": {"type": "string", "description": "easy / medium / hard"},
                "exclude_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": [],
        },
        fn=_run,
    )


def make_score_tool() -> Tool:
    async def _run(answer: str, question_id: str = "",
                   question: str = "") -> dict:
        return score_answer(answer, question_id=question_id, question=question)

    return Tool(
        name="score_answer",
        description=(
            "按题目关键要点给候选人的回答打 0-100 分并返回缺失要点，用于模拟面试评分。"
            "必须传 answer；优先传 question_id，不知道 id 时可以传题目原文 question 自动匹配。"
            "用户要求评价、批改或给回答打分时使用；不要用于抽题或知识检索。"
        ),
        schema={
            "type": "object",
            "properties": {
                "answer": {"type": "string", "description": "候选人的回答"},
                "question_id": {"type": "string", "description": "题库中的题目 id（可选）"},
                "question": {"type": "string", "description": "题目原文（不知道 id 时传）"},
            },
            "required": ["answer"],
        },
        fn=_run,
    )
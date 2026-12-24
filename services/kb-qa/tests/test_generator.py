"""generator 纯函数测试：不联网、不花 token。"""
from app.services.generator import (build_context, build_messages,
                                    check_citations, extract_citations)


def test_build_context_numbering():
    """片段必须按 1,2,3 编号，并带来源定位。"""
    hits = [
        {"meta": {"doc_id": "d1", "chunk_index": 0}, "text": "第一段"},
        {"meta": {"doc_id": "d2", "chunk_index": 3}, "text": "第二段"},
    ]
    ctx = build_context(hits)
    assert "[1] (d1#0) 第一段" in ctx
    assert "[2] (d2#3) 第二段" in ctx


def test_build_messages_keeps_question_and_context():
    hits = [{"meta": {"doc_id": "d1", "chunk_index": 0}, "text": "资料A"}]
    msgs = build_messages("问题X", hits)
    assert msgs[0]["role"] == "system" and msgs[0]["content"]
    assert msgs[-1]["role"] == "user"
    assert "资料A" in msgs[-1]["content"]
    assert "问题X" in msgs[-1]["content"]


def test_build_messages_includes_few_shot_pair():
    hits = [{"meta": {"doc_id": "d1", "chunk_index": 0}, "text": "资料A"}]
    roles = [m["role"] for m in build_messages("问题X", hits)]
    assert roles == ["system", "user", "assistant", "user"]


def test_check_citations_all_valid():
    assert check_citations("结论一[1]，结论二[2]", 3) == []


def test_check_citations_catches_out_of_range():
    assert check_citations("答案[1][5]", 3) == [5]


def test_check_citations_tolerates_non_numeric():
    assert check_citations("见 [abc] 与 [1]", 3) == []


def test_extract_citations_dedup_and_sort():
    """合法编号去重升序：评测脚本靠它判断"有没有引用依据"。"""
    assert extract_citations("A[2]，B[1]，C[2]", 3) == [1, 2]


def test_extract_citations_ignores_out_of_range():
    """越界编号不进 citations，只进 bad_citations。"""
    assert extract_citations("答案[1][5]", 3) == [1]
    assert check_citations("答案[1][5]", 3) == [5]

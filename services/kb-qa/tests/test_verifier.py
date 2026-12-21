import pytest
from app.agent.verifier import verify


# ---------- 基础三档 ----------
@pytest.mark.parametrize("answer,cites,bad,hits,expect", [
    # accept
    ("根据资料，X 功能如下[1]。", [1], [], 3, "accept"),
    ("综合来看[1][2][3]。", [1, 2, 3], [], 3, "accept"),

    # retry
    ("答案[1][9]", [1], [9], 3, "retry"),          # bad_citations 触发
    ("答案无引用", [], [], 3, "retry"),             # 有内容但缺引用
    ("答案[99]", [99], [], 3, "retry"),             # 双保险：未过滤的越界编号
    ("答案[0]", [0], [], 3, "retry"),               # 0-indexed 视为越界

    # refuse
    ("", [1], [], 3, "refuse"),                     # 空答案
    ("   \n\t  ", [1], [], 3, "refuse"),            # 纯空白
    ("...！！！？？？", [1], [], 3, "refuse"),       # 只有标点
    ("正常答案", [1], [], 0, "refuse"),             # hits=0
])
def test_verify_three_tiers(answer, cites, bad, hits, expect):
    assert verify(answer, cites, bad, 3, hits).action == expect


# ---------- 拒答检测：强信号 ----------
@pytest.mark.parametrize("answer", [
    "资料中没有提及",
    "资料中未提及",
    "无法根据资料回答",
    "无法从给定资料回答",
    "知识库未包含相关信息",
    "未找到相关信息",
    "检索结果为空",
])
def test_refuse_strong_phrases(answer):
    """强拒答话术 + 无引用 → refuse"""
    assert verify(answer, [], [], 3, 3).action == "refuse"


# ---------- 拒答检测：前导噪音剥离 ----------
@pytest.mark.parametrize("answer", [
    "**资料中没有提及**",
    "**抱歉，资料中没有提及。**",
    "很抱歉，资料中没有提及。",
    "根据检索结果，资料中没有提及。",
    "> 资料中没有提及",
    "# 资料中没有提及",
    "- 资料中没有提及",
    "「资料中没有提及」",
    "  资料中没有提及  ",
])
def test_refuse_with_leading_noise(answer):
    """前导 markdown 符号/语气词不应导致漏判"""
    assert verify(answer, [], [], 3, 3).action == "refuse"


# ---------- 拒答检测：弱信号 + 长度约束 ----------
def test_refuse_weak_phrase_short():
    """弱信号 + 短答案 → refuse"""
    assert verify("没有找到相关信息。", [], [], 3, 3).action == "refuse"


def test_accept_weak_phrase_long():
    """弱信号 + 长答案 → 不判拒答"""
    long_answer = "没有找到相关信息，但我可以补充说明[1]。" + "补充内容。" * 50
    assert verify(long_answer, [1], [], 3, 3).action == "accept"


# ---------- 核心回归：部分拒答但有有效内容 → accept ----------
@pytest.mark.parametrize("answer,cites", [
    ("资料中没有提及价格，但功能如下[1]。", [1]),
    ("资料中未提及 X，但提到了 Y[1][2]。", [1, 2]),
    ("关于'资料中没有提及'这一表述[1]。", [1]),
    ("作为AI助手，我根据资料回答[1]。", [1]),
    ("资料中没有提及，不过根据通用知识[1]。", [1]),
])
def test_partial_refuse_with_valid_citation_accepts(answer, cites):
    """★ 核心回归：提到资料不足但有合法引用 → accept（旧逻辑会误判 refuse）"""
    assert verify(answer, cites, [], 3, 3).action == "accept"


# ---------- 裁决优先级 ----------
def test_empty_answer_beats_no_hits():
    """空答案优先级最高，即使 hits=0 也报'答案为空'"""
    v = verify("", [], [], 3, 0)
    assert v.action == "refuse"
    assert v.reason == "答案为空"


def test_no_hits_beats_refuse_phrase():
    """hits=0 优先于拒答文案"""
    v = verify("资料中没有提及", [], [], 3, 0)
    assert v.action == "refuse"
    assert v.reason == "检索无结果"


def test_bad_citations_beats_refuse_phrase():
    """★ 引用越界优先于拒答文案（内容可能有价值，回灌修正）"""
    v = verify("资料中没有提及[99]", [1], [99], 3, 3)
    assert v.action == "retry"


def test_no_citation_refuse_phrase_refuses():
    """无引用 + 明确拒答 → refuse（retry 无意义）"""
    v = verify("资料中没有提及", [], [], 3, 3)
    assert v.action == "refuse"
    assert v.reason == "模型判定资料不足"


# ---------- strict_rag 开关 ----------
def test_strict_rag_true_refuses_on_no_hits():
    v = verify("正常答案", [1], [], 3, 0, strict_rag=True)
    assert v.action == "refuse"


def test_strict_rag_false_accepts_on_no_hits():
    """非严格模式：检索为空但有内容+合法引用 → accept"""
    v = verify("基于通用知识回答[1]。", [1], [], 3, 0, strict_rag=False)
    assert v.action == "accept"


def test_strict_rag_false_no_citation_retries():
    """非严格模式：检索为空且无引用 → retry"""
    v = verify("基于通用知识回答。", [], [], 3, 0, strict_rag=False)
    assert v.action == "retry"


# ---------- meta 可观测字段 ----------
def test_meta_populated():
    v = verify("答案[1]", [1], [], 5, 3)
    assert v.meta["hits"] == 3
    assert v.meta["n_chunks"] == 5
    assert v.meta["n_citations"] == 1
    assert v.meta["n_bad"] == 0


def test_meta_records_bad():
    v = verify("答案", [99], [99], 5, 3)
    assert v.meta["bad"] == [99]
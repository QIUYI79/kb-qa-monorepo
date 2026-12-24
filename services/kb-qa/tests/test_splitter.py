"""splitter 单元测试。
零依赖：不需要 DB、不需要 API key、不需要网络。
"""
import pytest

from app.services.splitter import split


def test_split_normal():
    """用例1：正常切分，验证核心行为"""
    text = "a" * 500
    chunks = split(text, size=200, overlap=50)
    # 起点 0/150/300/450 → 4 块（最后一块 50 字符）
    assert len(chunks) == 4
    assert all(len(c) <= 200 for c in chunks)
    assert chunks[0] == text[:200]


def test_split_short_text_kept():
    """用例2：短文本不能被静默丢弃（D4 踩过的坑）"""
    assert split("短文本") == ["短文本"]


def test_split_empty():
    """用例3：空文本返回空列表，不报错"""
    assert split("") == []


@pytest.mark.parametrize("size,overlap", [(100, 100), (100, 150), (50, 60)])
def test_split_overlap_ge_size_raises(size, overlap):
    """用例4：overlap >= size 必须显式抛错（而不是死循环）"""
    with pytest.raises(ValueError, match="必须小于"):
        split("x" * 500, size=size, overlap=overlap)


def test_split_overlap_is_real():
    """用例5：相邻块确实重叠 —— 验证 overlap 语义，不只是验证长度"""
    text = "0123456789" * 30          # 300 字符
    chunks = split(text, size=100, overlap=20)
    assert chunks[0][-20:] == chunks[1][:20]   # 前块尾 20 == 后块头 20


# ───────────────────── 3.2 markdown 递归 + 父子块 ─────────────────────

from app.services.splitter import split_markdown, split_parent_child  # noqa: E402

MD = (
    "# CORS 指南\n\n"
    "## 什么是 CORS\n\n"
    "CORS（跨源资源共享）是一种基于 HTTP 头的机制，允许服务器标示其他源。\n\n"
    "它通过一组响应头告诉浏览器，哪些跨源请求可以被允许。\n\n"
    "## 预检请求\n\n"
    "预检请求使用 OPTIONS 方法发起。\n\n"
    "浏览器在发送可能影响服务器数据的跨源请求前，会先发一个预检请求。\n"
)


def test_markdown_chunks_not_exceed_size_and_keep_heading():
    chunks = split_markdown(MD, size=200, overlap=0)
    assert chunks and all(len(c) <= 200 for c in chunks)
    # 含正文的块必须带着它的标题（标题和正文不被切散）
    opt = [c for c in chunks if "预检请求使用 OPTIONS" in c]
    assert opt and "## 预检请求" in opt[0]


def test_markdown_recurses_on_paragraphs_not_cutting_sentences():
    para1 = "第一段" + "甲" * 60 + "。"
    para2 = "第二段" + "乙" * 60 + "。"
    text = f"## 节\n\n{para1}\n\n{para2}"
    chunks = split_markdown(text, size=90, overlap=0)
    # 每段 60+ 字、合起来超 90：应整段成块，不把句子从中间切开
    assert any(para1 in c for c in chunks)
    assert any(para2 in c for c in chunks)
    assert all(len(c) <= 90 for c in chunks)


def test_markdown_long_paragraph_falls_back_to_sentence_or_hard_cut():
    long_para = "。".join(["这是一个很长的句子用来测试递归切分" + str(i) for i in range(20)]) + "。"
    chunks = split_markdown(long_para, size=60, overlap=0)
    assert all(len(c) <= 60 for c in chunks)
    assert "".join(chunks).strip() != ""                # 内容没被丢光


def test_markdown_empty_returns_empty():
    assert split_markdown("") == []
    assert split_markdown("   \n ") == []


def test_parent_child_parent_contains_child_and_index():
    items = split_parent_child(MD, parent_size=260, child_size=100, overlap=20)
    assert items
    for it in items:
        assert it["child"].strip()
        assert it["child"] in it["parent"]
        assert len(it["child"]) <= 100
        assert isinstance(it["parent_index"], int)
    assert sorted({it["parent_index"] for it in items}) == list(
        range(max(it["parent_index"] for it in items) + 1))


def test_parent_child_rejects_child_bigger_than_parent():
    with pytest.raises(ValueError, match="parent_size"):
        split_parent_child("abc", parent_size=100, child_size=200)


def test_build_chunks_uses_markdown_strategy(tmp_path, monkeypatch):
    from app.services.ingest import build_chunks

    p = tmp_path / "a.md"
    p.write_text(MD, encoding="utf-8")
    fixed = build_chunks(p, size=200, overlap=50)
    monkeypatch.setenv("SPLITTER", "markdown")
    md = build_chunks(p, size=200, overlap=50)
    assert md != fixed
    assert any(c.startswith("## 预检请求") for c in md)

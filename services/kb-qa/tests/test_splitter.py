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

"""bm25 + RRF 单测（3.11）。零依赖、不联网。"""
from app.services.bm25 import BM25Index, rrf_fuse, tokenize


def test_tokenize_mixed_cn_en():
    toks = tokenize("Access-Control-Allow-Origin 是跨源资源共享的响应头")
    assert "access" in toks and "origin" in toks and "control" in toks
    assert "跨源" in toks and "响应" in toks


def test_bm25_ranks_exact_term_first():
    docs = [
        "CORS 预检请求使用 OPTIONS 方法发起，服务器返回 204。",
        "Redis 支持 String、List、Set、Hash、ZSet 五种数据类型。",
        "浏览器缓存分为强缓存和协商缓存。",
    ]
    idx = BM25Index(docs)
    hits = idx.search("OPTIONS 预检请求", k=3)
    assert hits and hits[0][0] == 0          # 精确术语命中最相关的那篇


def test_bm25_returns_empty_when_no_term_matches():
    idx = BM25Index(["CORS 预检请求", "Redis 数据类型"])
    assert idx.search("kubernetes pod") == []


def test_rrf_fusion_orders_by_rank_sum():
    # a 在两路都排第 1 → 分数最高；b 只在一路第 2；c 只在一路第 3
    fused = rrf_fuse([["a", "b", "c"], ["a", "c"]], k=60)
    assert fused[0] == "a"
    assert set(fused) == {"a", "b", "c"}
    assert fused.index("c") < fused.index("b")   # c: 1/(60+3)+1/(60+2) > b: 1/(60+2)


def test_rrf_fusion_handles_disjoint_and_duplicate_ids():
    assert rrf_fuse([]) == []
    assert rrf_fuse([[], ["x"]]) == ["x"]
    # 同一路里重复 id 只应加一次吗？实现按出现累加——这里只断言去重后返回单个
    assert rrf_fuse([["x", "x"]]) == ["x"]
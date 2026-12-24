"""bm25: 纯 Python BM25Okapi + 中英混合 tokenize + RRF 融合。零第三方依赖。

为什么补 BM25：向量检索对「精确术语 / 编号 / 专有名词」会被语义稀释，
BM25 靠字面命中补这块短板；两路结果用 RRF 按排名融合（量纲不同，不能直接加分）。
"""
import math
import re
from collections import Counter

_WORD = re.compile(r"[a-zA-Z0-9_]+")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_STOP = {
    "的", "了", "是", "在", "和", "与", "及", "或", "也", "都", "就",
    "a", "an", "the", "is", "are", "was", "of", "to", "in", "and", "or",
    "for", "on", "with", "what", "how", "why", "do", "does",
}


def tokenize(text: str) -> list[str]:
    """英文/数字按词（小写），中文按 bigram（无 jieba 依赖，词面召回够用）。"""
    t = (text or "").lower()
    tokens = _WORD.findall(t)
    for seg in _CJK.findall(t):
        if len(seg) == 1:
            tokens.append(seg)
        else:
            tokens.extend(seg[i:i + 2] for i in range(len(seg) - 1))
    return [w for w in tokens if w not in _STOP]


class BM25Index:
    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.texts = list(texts)
        self.k1, self.b = k1, b
        self._docs = [tokenize(t) for t in self.texts]
        self._tf = [Counter(d) for d in self._docs]
        self._dl = [len(d) for d in self._docs]
        self.n = len(self._docs)
        self.avgdl = (sum(self._dl) / self.n) if self.n else 0.0
        self._df: Counter = Counter()
        for d in self._docs:
            self._df.update(set(d))

    def _idf(self, term: str) -> float:
        df = self._df.get(term, 0)
        return math.log((self.n - df + 0.5) / (df + 0.5) + 1.0)

    def scores(self, query: str) -> list[float]:
        q = tokenize(query)
        out: list[float] = []
        for tf, dl in zip(self._tf, self._dl):
            s = 0.0
            norm = 1.0 if not self.avgdl else (1 - self.b + self.b * dl / self.avgdl)
            for term in q:
                f = tf.get(term, 0)
                if not f:
                    continue
                s += self._idf(term) * f * (self.k1 + 1) / (f + self.k1 * norm)
            out.append(s)
        return out

    def search(self, query: str, k: int = 10) -> list[tuple[int, float]]:
        """返回 [(文档下标, 分数)]，按分数降序；分数为 0 的不返回。"""
        sc = self.scores(query)
        ranked = [(i, s) for i, s in enumerate(sc) if s > 0]
        ranked.sort(key=lambda x: (-x[1], x[0]))
        return ranked[:k]


def rrf_fuse(rankings: list[list[str]], k: int = 60) -> list[str]:
    """Reciprocal Rank Fusion：score(d) = Σ 1/(k + rank_i(d))，rank 从 1 开始。

    rankings：每一路是 id 的有序列表（越靠前分越高）。返回融合后的 id 列表。
    """
    acc: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, start=1):
            acc[cid] = acc.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(acc, key=lambda cid: (-acc[cid], cid))
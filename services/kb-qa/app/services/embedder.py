"""向量化嵌入服务"""
"""embedder: embedding 抽象层。
FakeEmbedder 用于开发与 CI（不联网、免费、可复现）；RealEmbedder 于 12.13 接入真模型。
"""
import hashlib
from typing import Protocol
import httpx

from app.config import get_api_key, get_env


class Embedder(Protocol):
    dim: int

    def embed(self, text: str) -> list[float]: ...


class FakeEmbedder:
    """确定性假向量：sha256 映射到固定维度。

    性质：相同文本 → 相同向量（可复现）；不同文本 → 不同向量。
    局限：语义相近的文本向量并不相近，所以检索质量差 —— 只能用于跑通链路与单测。
    """

    def __init__(self, dim: int = 384):
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        if not text or not text.strip():
            raise ValueError("embed 输入不能为空")
        raw = hashlib.sha256(text.encode("utf-8")).digest()   # 32 bytes
        buf = (raw * (self.dim // len(raw) + 1))[: self.dim]
        return [b / 255.0 for b in buf]

class RealEmbedder:
    """真实 embedding：硅基流动 bge-large-zh-v1.5，1024 维。"""

    dim = 1024

    def __init__(self, base_url: str | None = None, model: str | None = None,
                 timeout: float = 30.0):
        self._api_key = get_api_key()                     # 构造即校验
        self._base_url = (base_url or get_env(
            "EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1")).rstrip("/")
        self._model = model or get_env("EMBEDDING_MODEL", "BAAI/bge-large-zh-v1.5")
        self._client = httpx.Client(timeout=timeout)       # 复用连接池

    def _post(self, payload_input: str | list[str]) -> list[dict]:
        """唯一网络出口：发请求、查状态码、校验维度。"""
        resp = self._client.post(
            f"{self._base_url}/embeddings",
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={"model": self._model, "input": payload_input},
        )
        if resp.status_code != 200:
            raise RuntimeError(
                f"embedding 请求失败 {resp.status_code}: {resp.text[:200]}")

        data = resp.json()["data"]
        for item in data:
            if len(item["embedding"]) != self.dim:
                raise RuntimeError(
                    f"向量维度不符：期望 {self.dim}，实际 {len(item['embedding'])}")
        return data

    def embed(self, text: str) -> list[float]:
        if not text or not text.strip():
            raise ValueError("embed 输入不能为空")
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        """批量向量化：按服务端 index 回填，不依赖返回顺序。"""
        if not texts:
            return []

        for i, t in enumerate(texts):
            if not t or not t.strip():
                raise ValueError(f"第 {i} 条文本为空，批量输入不允许空串")

        out = [None] * len(texts)

        for start in range(0, len(texts), batch_size):
            data = self._post(texts[start:start + batch_size])
            for item in data:
                idx = start + int(item["index"])
                out[idx] = item["embedding"]

        missing = [i for i, v in enumerate(out) if v is None]
        if missing:
            raise RuntimeError(f"embedding 返回数量不足，缺失下标: {missing[:5]}")
        return out

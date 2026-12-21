"""ingest: 写链路业务编排（解析 → 分块 → 向量化 → 写向量库）。

只依赖 parser / splitter / embedder / VectorStore，不碰 DB、不碰 HTTP。
worker 只负责调它 + 回写状态，所以这段逻辑可以脱离 Celery 单测。
"""
import hashlib
from pathlib import Path

from app.services.parser import parse_file
from app.services.splitter import split


def build_chunks(path: str | Path, size: int = 200, overlap: int = 50) -> list[str]:
    """文件 → 分块列表。纯编排，可单独调用（不依赖 DB / 网络）。"""
    text = parse_file(path)
    return split(text, size=size, overlap=overlap)


def compute_fingerprint(md5: str, chunk_size: int, overlap: int, embed_model: str) -> str:
    """幂等键：文件内容 + 切片参数 + embedding 模型。

    只判 md5 不够 —— 改了 chunk_size 或换了模型，旧向量就不兼容，必须整体重跑。
    """
    raw = f"{md5}|{chunk_size}|{overlap}|{embed_model}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def run_ingest(file_path: str | Path,
               tenant_id: str,
               doc_id: str,
               store,
               embedder,
               chunk_size: int = 200,
               overlap: int = 50) -> int:
    """文件 → 向量入库，返回写入的块数。

    顺序固定：解析分块 → 批量向量化 → 一次性写库。
    向量库不支持事务，所以"删旧 + 写新"统一由 VectorStore.add 内部完成。
    """
    chunks = build_chunks(file_path, size=chunk_size, overlap=overlap)
    if not chunks:
        raise ValueError(f"分块结果为空: {file_path}")

    # 批量：一次 HTTP 打 32 条，而不是 N 次请求
    # FakeEmbedder 只有 embed()，没有 embed_batch()，所以这里降级兼容
    if hasattr(embedder, "embed_batch"):
        vectors = embedder.embed_batch(chunks)
    else:
        vectors = [embedder.embed(c) for c in chunks]

    # 调用方为 VectorStore 时，ID 由它内部拼成 {tenant}:{doc}:{i}，先删旧块再 upsert
    # 注意：这里会把 tenant_id / doc_id 转成字符串，和 chat 链路的字符串类型保持一致
    written = store.add(tenant_id=str(tenant_id),
                        doc_id=str(doc_id),
                        chunks=chunks,
                        vectors=vectors)
    return written

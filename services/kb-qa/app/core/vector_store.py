"""向量库封装，chroma 增删查"""
"""vector_store: Chroma 唯一封装层（补丁① 落点）。
铁律：tenant_id 必填、无默认值 —— 结构上不允许漏传。
"""
import logging
from functools import lru_cache
from pathlib import Path

import chromadb
from chromadb.api.shared_system_client import SharedSystemClient

log = logging.getLogger(__name__)

_DB_DIR = Path(__file__).resolve().parents[2] / "chroma_db"


@lru_cache(maxsize=1)
def _persistent_client():
    """全进程只允许一个 PersistentClient。

    之前 kb.py 和 chat.py 各自 @lru_cache 一个 _get_store()，等于同一份
    chroma.sqlite3 被两条连接同时打开。Chroma 要求同 path 单实例：
    一条连接写入 / 删除后，另一条连接内存里的 HNSW 索引是旧的，查询会抛
    `InternalError: Error finding id`（metadata 与向量索引 divergence）。
    单例化后所有 VectorStore 共享同一个 client。
    """
    _DB_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(_DB_DIR))


def _reset_persistent_client() -> None:
    """丢掉进程内的持久化 client，下一次 _persistent_client() 重新从磁盘开。

    为什么要这个：API 进程和 Celery worker 是两个进程、各开一个 PersistentClient。
    worker 写入新向量后，API 进程内存里的 HNSW 段状态是旧的，下一次 query 会抛
    `InternalError: Error finding id`（或 `Error creating hnsw segment reader:
    Nothing found on disk`，取决于旧状态停在哪一步）。
    chromadb 没有「重新读盘」的公开方法，只能清 Python 侧 system 缓存再新建 client。
    旧 client 清缓存后不能再碰，所以 VectorStore 不能把 client 固化在 __init__（见 _client）。
    """
    _persistent_client.cache_clear()
    SharedSystemClient.clear_system_cache()


def _tenant_where(tenant_id: str, where: dict | None) -> dict:
    """tenant_id 永远服务端注入；where 里的 tenant_id 会被丢弃，不能越权覆盖。"""
    if not where:
        return {"tenant_id": tenant_id}
    extra = [
        {k: v} for k, v in where.items()
        if k != "tenant_id" and v is not None
    ]
    if not extra:
        return {"tenant_id": tenant_id}
    return {"$and": [{"tenant_id": tenant_id}, *extra]}


class VectorStore:
    def __init__(self, client=None, collection_name: str = "kb_chunks"):
        # 默认持久化；内存版只能由测试显式注入。
        # 持久化 client 不在 __init__ 固化：走 _client property 每次取单例，
        # 这样 _reset_persistent_client() 之后所有实例自动换到新 client。
        self._injected_client = client
        self._name = collection_name

    @property
    def _client(self):
        if self._injected_client is not None:
            return self._injected_client
        return _persistent_client()

    def _coll(self):
        return self._client.get_or_create_collection(self._name)

    def _ids_of(self, tenant_id: str, doc_id: str) -> list[str]:
        """按「租户 + 文档」取出精确 id 列表。

        为什么不直接 delete(where=...)：chromadb 1.5.x 的 Rust 引擎在
        delete(where=) 之后，HNSW 索引里会残留被删的 id，下一次 query 就抛
        `InternalError: Error finding id`（本次线上 500 的真实原因）。
        get(where=) 走 sqlite 元数据、结果精确，再 delete(ids=...) 按 id 删，
        索引能正常回收。
        """
        got = self._coll().get(where={"$and": [
            {"tenant_id": str(tenant_id)},
            {"doc_id": str(doc_id)},
        ]})
        return list(got["ids"])

    def add(self, tenant_id: str, doc_id: str,
            chunks: list[str], vectors: list[list[float]],
            metas: list[dict] | None = None,
            extra_meta: dict | None = None) -> int:
        # ✅ 新增这一行：强制转为字符串，防御外部传入 int
        tenant_id = str(tenant_id)

        if not tenant_id:
            raise ValueError("tenant_id 不能为空")            # 必填，无默认
        coll = self._coll()

        # ① 先删该租户该文档的旧块：文档变短时不残留"幽灵片段"
        old_ids = self._ids_of(tenant_id, doc_id)
        if old_ids:
            coll.delete(ids=old_ids)

        # 元数据：基础三字段 + 共享额外字段（doc_type 等）+ 每块额外字段（parent_text 等）
        metadatas = []
        for i in range(len(chunks)):
            meta = {"tenant_id": tenant_id, "doc_id": doc_id, "chunk_index": i}
            if extra_meta:
                meta.update({k: v for k, v in extra_meta.items() if v is not None})
            if metas and i < len(metas) and metas[i]:
                meta.update(metas[i])
            metadatas.append(meta)

        # ② ID 带租户前缀：不同租户上传同名文件不再撞车
        #    ③ 用 upsert：同 ID 重复写变成覆盖，不再静默丢弃
        coll.upsert(
            ids=[f"{tenant_id}:{doc_id}:{i}" for i in range(len(chunks))],
            documents=chunks,
            embeddings=vectors,
            metadatas=metadatas,
        )
        return len(chunks)

    def query(self, tenant_id: str, query_vector: list[float],
              top_k: int = 3, where: dict | None = None) -> list[dict]:
        """tenant_id 强制注入；where 只接受等值条件（doc_type/doc_id…），不能覆盖 tenant_id。"""
        tenant_id = str(tenant_id)

        if not tenant_id:
            raise ValueError("tenant_id 不能为空")            # 漏传直接炸
        cond = _tenant_where(tenant_id, where)
        try:
            return self._query_once(tenant_id, query_vector, top_k, cond)
        except chromadb.errors.InternalError:
            # 测试注入的 client 是单进程内存版，不会有跨进程索引过期，原样抛
            if self._injected_client is not None:
                raise
            # 另一个进程（worker）刚写过向量，本进程内存里的 HNSW 状态是旧的。
            # 重置 client 重新从磁盘读一次再试；还不行就把异常抛出去。
            log.warning("chroma query 失败（疑似跨进程写入后本进程索引过期），重置 client 重试一次")
            _reset_persistent_client()
            return self._query_once(tenant_id, query_vector, top_k, cond)

    def _query_once(self, tenant_id: str, query_vector: list[float],
                    top_k: int, cond: dict | None = None) -> list[dict]:
        coll = self._coll()
        total = coll.count()
        if total == 0:
            return []
        res = coll.query(
            query_embeddings=[query_vector],
            # 不能写 min(top_k, coll.count())：count 是全局计数（含别的租户），
            # 而 where 会再过滤一次，n_results 大于该租户实际块数时 Chroma 会报
            # "Number of requested results is greater than number of elements"。
            # 交给 Chroma 自己截断，不足 top_k 就少返回几条。
            n_results=top_k,
            where=cond or {"tenant_id": tenant_id},           # ★ 强制注入
        )
        return [
            {"chunk_id": cid, "text": doc, "score": dist, "meta": meta}
            for cid, doc, dist, meta in zip(
                res["ids"][0], res["documents"][0],
                res["distances"][0], res["metadatas"][0],
            )
        ]

    def get_all(self, tenant_id: str) -> list[dict]:
        """取某租户全部块（BM25 混合检索建索引、离线评测用）。无 score。"""
        tenant_id = str(tenant_id)
        if not tenant_id:
            raise ValueError("tenant_id 不能为空")
        got = self._coll().get(where={"tenant_id": tenant_id})
        return [
            {"chunk_id": cid, "text": doc, "meta": meta or {}}
            for cid, doc, meta in zip(
                got.get("ids") or [], got.get("documents") or [],
                got.get("metadatas") or [],
            )
        ]

    def reset(self) -> None:
        """删除整个集合（开发期重灌 / 换模型重建用）。"""
        try:
            self._client.delete_collection(self._name)
        except Exception:
            pass          # 集合本来不存在就忽略；各版本异常类型不统一，不硬编码


    def count_doc(self, tenant_id: str, doc_id: str) -> int:
        """某文档在库里的块数，列表接口的 chunk_count 用。

        用 get(where=...) 而不是 count()：Chroma 的 count() 不接受 where 过滤。
        注意这是按文档查一次，文档多了要改成批量；当前个位数文档够用。
        """
        return len(self._ids_of(tenant_id, doc_id))

    def delete_doc(self, tenant_id: str, doc_id: str) -> None:
        """硬删某文档的全部块，删文档接口用。

        两个条件都必须带：只传 doc_id 会删掉别的租户的同号文档 —— 这是最危险的越权。
        先取 id 再按 id 删，原因见 _ids_of 的说明（绕开 delete(where=) 的索引残留）。
        """
        ids = self._ids_of(tenant_id, doc_id)
        if ids:
            self._coll().delete(ids=ids)

    def count(self) -> int:
        """集合内条目数。"""
        return self._coll().count()

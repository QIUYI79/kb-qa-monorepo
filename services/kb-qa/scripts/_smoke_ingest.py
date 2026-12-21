"""冒烟：不接 Celery，直接调 run_ingest，验证 service 层能独立工作。

用独立 collection（kb_smoke），不污染 kb_chunks_v2。
"""
from app.core.vector_store import VectorStore
from app.services.embedder import RealEmbedder
from app.services.ingest import run_ingest

store = VectorStore(collection_name="kb_smoke")

n = run_ingest(
    file_path="data/files/redis-01-data-types.md",
    tenant_id="1",
    doc_id="smoke-doc",
    store=store,
    embedder=RealEmbedder(),
)
print("写入块数:", n)
print("collection count:", store.count())
print("抽查一条:", store.query("1", RealEmbedder().embed("Redis 有哪些数据类型"), top_k=2))

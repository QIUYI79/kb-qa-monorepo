from app.core.vector_store import VectorStore

store = VectorStore(collection_name="kb_chunks_v2")
got = store._coll().get(where={"tenant_id": "1"}, include=["documents", "metadatas"])
rows = sorted(
    zip(got["ids"], got["documents"], got["metadatas"]),
    key=lambda x: x[2]["chunk_index"]
)

for cid, text, meta in rows:
    print(f"{cid} idx={meta['chunk_index']} len={len(text)} :: {text.replace(chr(10), ' ')}")

"""清理 kb_chunks_v2 里的孤儿向量。

孤儿定义：metadata.doc_id 不是纯数字。
  - 新链路写入：doc_id = document.id（整数），如 1、2
  - 12-14 的 _ingest_to_chroma.py 直灌：doc_id = 文件名，如 http-02-cors
文件名的那些没有对应的 document 行，属于孤儿，会在检索时污染"内容相关性"。
"""
import sys
from collections import Counter
from pathlib import Path

import chromadb

DB = Path(__file__).resolve().parents[1] / "chroma_db"
COLL = "kb_chunks_v2"

client = chromadb.PersistentClient(path=str(DB))
print("collections:", [c.name for c in client.list_collections()])

col = client.get_collection(COLL)
data = col.get(include=["metadatas"])
ids = data["ids"]
metas = data["metadatas"]
print(f"[{COLL}] 总块数 = {len(ids)}")

orphans = []
for cid, m in zip(ids, metas):
    doc_id = str((m or {}).get("doc_id", ""))
    if not doc_id.isdigit():
        orphans.append(cid)

print(f"孤儿块 = {len(orphans)}")
print("孤儿分布（租户:doc_id -> 块数）:")
for prefix, n in Counter(
    ":".join(cid.split(":")[:2]) for cid in orphans
).most_common():
    print(f"   {prefix}  ->  {n}")

# 合法块按租户统计，删完对照用
valid = Counter(str((m or {}).get("tenant_id")) for cid, m in zip(ids, metas)
                if str((m or {}).get("doc_id", "")).isdigit())
print("合法块按租户:", dict(valid))

if "--apply" not in sys.argv:
    print("\n[DRY-RUN] 加 --apply 才真删")
    raise SystemExit(0)

if orphans:
    col.delete(ids=orphans)
    print(f"\n已删除 {len(orphans)} 块，剩余 {col.count()}")

after = col.get(include=["metadatas"])
bad = [cid for cid, m in zip(after["ids"], after["metadatas"])
       if not str((m or {}).get("doc_id", "")).isdigit()]
print(f"复查：剩余孤儿 = {len(bad)}")
"""查看 task / document 当前状态，定位链路卡在哪一步。"""
import sqlite3

con = sqlite3.connect(r"D:\kb-qa\kb.db")

print("== task ==")
for row in con.execute(
    "select id, tenant_id, document_id, status, progress, retry_count, "
    "substr(coalesce(error,''),1,80) from task order by id desc limit 5"
):
    print(row)

print("== document ==")
for row in con.execute(
    "select id, tenant_id, filename, status, "
    "substr(coalesce(ingest_fingerprint,''),1,12) from document order by id desc limit 5"
):
    print(row)

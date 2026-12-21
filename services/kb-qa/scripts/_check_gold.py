"""核对 30 条 case 的 gold 是否真实存在，并打印对应 chunk 文本供人工复核。

用法：& .\.venv\Scripts\python.exe -m scripts._check_gold
"""
import chromadb

from scripts._bench_mode import CASES, check_case_classification


def main():
    check_case_classification()
    print(f"分类自检通过：共 {len(CASES)} 条，"
          f"single={sum(c['type'] == 'single' for c in CASES)}，"
          f"multi={sum(c['type'] == 'multi' for c in CASES)}")

    client = chromadb.PersistentClient(path="chroma_db")
    col = client.get_collection("kb_chunks_v2")
    got = col.get(where={"tenant_id": "1"}, include=["documents"])
    docs = dict(zip(got["ids"], got["documents"]))

    missing = []
    for i, case in enumerate(CASES, start=1):
        print(f"\n[{i}] ({case['type']}) {case['q']}")
        for g in case["gold"]:
            if g not in docs:
                missing.append((case["q"], g))
                print(f"    MISSING: {g}")
            else:
                print(f"    {g} :: {docs[g].replace(chr(10), ' ')[:110]}")

    if missing:
        print("\n❌ 有不存在的 gold:", missing)
    else:
        print("\n✅ 所有 gold id 都存在于 tenant 1 的 chunk 中")


if __name__ == "__main__":
    main()
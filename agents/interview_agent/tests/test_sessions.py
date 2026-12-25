from interview_agent.sessions import SessionMemoryStore


def test_store_seeds_history_and_isolates_sessions():
    store = SessionMemoryStore(max_sessions=10)
    mem = store.get_or_create(
        "s1",
        seed_messages=[
            {"role": "user", "content": "上一轮问题"},
            {"role": "assistant", "content": "上一轮回答"},
        ],
    )
    assert [m["role"] for m in mem.messages] == ["user", "assistant"]
    assert store.get_or_create("s1") is mem

    other = store.get_or_create("s2")
    assert other is not mem
    assert other.messages == []

    store.clear("s1")
    assert store.get("s1") is None
    assert store.count() == 1


def test_store_evicts_oldest_session_when_full():
    store = SessionMemoryStore(max_sessions=2)
    store.get_or_create("s1")
    store.get_or_create("s2")
    store.get_or_create("s3")
    assert store.count() == 2
    assert store.get("s1") is None
    assert store.get("s2") is not None
    assert store.get("s3") is not None
    # 再次访问 s2 会刷新 LRU 顺序
    store.get_or_create("s2")
    store.get_or_create("s4")
    assert store.get("s3") is None
    assert store.get("s2") is not None
    assert store.get("s4") is not None
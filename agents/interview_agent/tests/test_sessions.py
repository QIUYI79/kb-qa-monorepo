from agent_runtime.memory import SessionMemory
from interview_agent.sessions import (
    DEFAULT_TTL_SECONDS,
    SessionMemoryStore,
    build_session_store,
)


class FakeRedis:
    """Minimal Redis subset: string set/get, EXPIRE, DEL, SCAN, PING errors."""

    def __init__(self, now):
        self.now = now
        self.data = {}
        self.expires_at = {}
        self.fail = False

    def _check(self):
        if self.fail:
            raise ConnectionError("redis down")

    def _purge(self):
        expired = [
            key for key, at in self.expires_at.items()
            if at is not None and at <= self.now[0]
        ]
        for key in expired:
            self.data.pop(key, None)
            self.expires_at.pop(key, None)

    def set(self, key, value, ex=None):
        self._check()
        self._purge()
        self.data[key] = value
        self.expires_at[key] = (
            self.now[0] + ex if ex is not None else None
        )
        return True

    def get(self, key):
        self._check()
        self._purge()
        return self.data.get(key)

    def expire(self, key, seconds):
        self._check()
        self._purge()
        if key not in self.data:
            return False
        self.expires_at[key] = self.now[0] + seconds
        return True

    def delete(self, *keys):
        self._check()
        self._purge()
        removed = 0
        for key in keys:
            if key in self.data:
                removed += 1
            self.data.pop(key, None)
            self.expires_at.pop(key, None)
        return removed

    def scan_iter(self, match=None):
        self._check()
        self._purge()
        prefix = (match or "").rstrip("*")
        return iter([key for key in list(self.data) if key.startswith(prefix)])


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


def test_redis_store_sets_ttl_and_restores_after_restart():
    now = [1000.0]
    fake = FakeRedis(now)
    store = SessionMemoryStore(
        redis_client=fake, ttl_seconds=1800, key_prefix="test:sess:",
        clock=lambda: now[0],
    )
    mem = store.get_or_create(
        "s1",
        seed_messages=[{"role": "user", "content": "更早的问题"}],
    )
    mem.append("user", "第一轮")
    mem.append("assistant", "回答:第一轮")
    store.save("s1", mem)

    key = "test:sess:s1"
    assert store.backend == "redis"
    assert fake.expires_at[key] == 1000.0 + 1800

    # 模拟进程重启：新 store 实例读同一个 Redis
    restarted = SessionMemoryStore(
        redis_client=fake, ttl_seconds=1800, key_prefix="test:sess:",
        clock=lambda: now[0],
    )
    restored = restarted.get_or_create("s1")
    assert restored is not mem
    assert [m["content"] for m in restored.messages] == [
        "更早的问题", "第一轮", "回答:第一轮",
    ]
    # 读取会续期 TTL
    now[0] += 600
    restarted.get("s1")
    assert fake.expires_at[key] == now[0] + 1800


def test_redis_store_preserves_summary_and_limits_and_expires():
    now = [50.0]
    fake = FakeRedis(now)
    store = SessionMemoryStore(
        redis_client=fake, ttl_seconds=30, key_prefix="test:sess:",
        clock=lambda: now[0],
    )
    mem = SessionMemory(max_messages=2)
    for i in range(4):
        mem.append("user" if i % 2 == 0 else "assistant", f"消息{i}")
    assert mem.summary
    store.save("s2", mem)

    restored = store.get("s2")
    assert restored is not None
    assert restored.summary == mem.summary
    assert restored.max_messages == 2
    assert [m["content"] for m in restored.messages] == [
        m["content"] for m in mem.messages
    ]

    now[0] += 31
    assert store.get("s2") is None
    assert store.get_or_create("s2").messages == []


def test_redis_store_clear_and_count():
    now = [0.0]
    fake = FakeRedis(now)
    store = SessionMemoryStore(
        redis_client=fake, ttl_seconds=60, key_prefix="test:sess:",
        clock=lambda: now[0],
    )
    store.save("a", SessionMemory())
    store.save("b", SessionMemory())
    fake.set("other:key", "keep", ex=60)
    assert store.count() == 2

    store.clear("a")
    assert store.get("a") is None
    assert store.count() == 1
    store.clear()
    assert store.count() == 0
    # 只清本应用前缀，不碰 Redis 里其他业务的 key
    assert fake.get("other:key") == "keep"


def test_redis_failure_falls_back_to_in_process_store():
    now = [0.0]
    fake = FakeRedis(now)
    store = SessionMemoryStore(
        redis_client=fake, ttl_seconds=1800, clock=lambda: now[0],
    )
    mem = store.get_or_create("s1")
    mem.append("user", "已经在 Redis 的会话")
    store.save("s1", mem)
    assert store.backend == "redis"

    # 中途 Redis 故障：写失败、读失败都回退本进程镜像，不抛异常
    fake.fail = True
    mem.append("user", "故障期间的追加")
    store.save("s1", mem)
    assert store.backend == "memory"
    again = store.get_or_create("s1")
    assert [m["content"] for m in again.messages] == [
        "已经在 Redis 的会话", "故障期间的追加",
    ]
    assert store.count() == 1
    store.clear("s1")
    assert store.get("s1") is None


def test_redis_failure_at_start_works_without_prior_cache():
    now = [0.0]
    fake = FakeRedis(now)
    fake.fail = True
    store = SessionMemoryStore(
        redis_client=fake, ttl_seconds=1800, clock=lambda: now[0],
    )
    mem = store.get_or_create("new")
    mem.append("user", "hi")
    store.save("new", mem)
    assert store.backend == "memory"
    assert store.get_or_create("new") is mem
    assert store.count() == 1


def test_build_session_store_reads_env(monkeypatch):
    monkeypatch.delenv("SESSION_REDIS_URL", raising=False)
    monkeypatch.delenv("SESSION_TTL_SECONDS", raising=False)
    memory_store = build_session_store()
    assert memory_store.backend == "memory"
    assert memory_store.ttl_seconds == DEFAULT_TTL_SECONDS

    now = [0.0]
    fake = FakeRedis(now)
    seen = {}

    def fake_from_url(url, **kwargs):
        seen["url"] = url
        seen["kwargs"] = kwargs
        return fake

    monkeypatch.setattr("redis.Redis.from_url", fake_from_url)
    monkeypatch.setenv("SESSION_REDIS_URL", "redis://example:6379/1")
    monkeypatch.setenv("SESSION_TTL_SECONDS", "90")
    monkeypatch.setenv("SESSION_MAX_ITEMS", "7")
    redis_store = build_session_store()
    assert redis_store.backend == "redis"
    assert redis_store.ttl_seconds == 90
    assert redis_store.max_sessions == 7
    assert seen["url"] == "redis://example:6379/1"
    assert seen["kwargs"]["decode_responses"] is True
    assert seen["kwargs"]["socket_connect_timeout"] == 0.5
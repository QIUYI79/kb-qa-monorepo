"""Session memory store for the interview_agent HTTP service.

Default is an in-process LRU store (single instance / tests). When
``SESSION_REDIS_URL`` is configured, sessions are written to Redis with a TTL
(``SESSION_TTL_SECONDS``, default 1800s) so they survive process restarts and
can be read by another instance. Any Redis error logs a warning and falls back
to the in-process LRU; chat requests never fail just because session storage
is unavailable.
"""
from __future__ import annotations

from collections import OrderedDict
import json
import logging
import time
from threading import Lock
from typing import Any

from agent_runtime.config import get_env
from agent_runtime.memory import SessionMemory

log = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 1800
DEFAULT_MAX_SESSIONS = 256
DEFAULT_KEY_PREFIX = "interview_agent:session:"
_REDIS_RETRY_SECONDS = 30.0


def _new_memory(seed_messages: list[dict[str, str]] | None = None) -> SessionMemory:
    memory = SessionMemory()
    for item in seed_messages or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user")
        content = str(item.get("content") or "")
        if content.strip():
            memory.append(role, content)
    return memory


def _encode_memory(memory: SessionMemory) -> str:
    return json.dumps(
        {
            "version": 1,
            "summary": memory.summary,
            "messages": memory.messages,
            "limits": {
                "max_messages": memory.max_messages,
                "max_item_chars": memory.max_item_chars,
                "max_total_chars": memory.max_total_chars,
                "summary_item_chars": memory.summary_item_chars,
            },
        },
        ensure_ascii=False,
    )


def _decode_memory(raw: Any) -> SessionMemory | None:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None

    messages: list[dict[str, str]] = []
    for item in data.get("messages") or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user")
        content = str(item.get("content") or "")
        if content:
            messages.append({"role": role, "content": content})

    limits = data.get("limits") if isinstance(data.get("limits"), dict) else {}

    def _limit(name: str, default: int) -> int:
        try:
            value = int(limits.get(name, default))
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    return SessionMemory(
        max_messages=_limit("max_messages", 8),
        max_item_chars=_limit("max_item_chars", 600),
        max_total_chars=_limit("max_total_chars", 3000),
        summary_item_chars=_limit("summary_item_chars", 80),
        messages=messages,
        summary=str(data.get("summary") or ""),
    )


class SessionMemoryStore:
    """Session store with Redis TTL backend and in-process LRU fallback."""

    def __init__(
        self,
        max_sessions: int = DEFAULT_MAX_SESSIONS,
        *,
        redis_client: Any | None = None,
        key_prefix: str = DEFAULT_KEY_PREFIX,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        clock=time.monotonic,
    ) -> None:
        self.max_sessions = max(1, int(max_sessions))
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.key_prefix = str(key_prefix)
        self._redis = redis_client
        self._redis_down_until = 0.0
        self._clock = clock
        self._sessions: OrderedDict[str, SessionMemory] = OrderedDict()
        self._lock = Lock()

    @property
    def backend(self) -> str:
        if self._redis is not None and self._clock() >= self._redis_down_until:
            return "redis"
        return "memory"

    def _key(self, session_id: str) -> str:
        return f"{self.key_prefix}{session_id}"

    def _mark_redis_ok(self) -> None:
        self._redis_down_until = 0.0

    def _mark_redis_failed(self, exc: Exception) -> None:
        self._redis_down_until = self._clock() + _REDIS_RETRY_SECONDS
        log.warning("Redis 会话存储不可用，回退进程内存储: %s", exc)

    def _local_get(self, sid: str) -> SessionMemory | None:
        with self._lock:
            memory = self._sessions.get(sid)
            if memory is not None:
                self._sessions.move_to_end(sid)
            return memory

    def _local_put(self, sid: str, memory: SessionMemory) -> None:
        with self._lock:
            self._sessions[sid] = memory
            self._sessions.move_to_end(sid)
            while len(self._sessions) > self.max_sessions:
                self._sessions.popitem(last=False)

    def _local_clear(self, sid: str | None = None) -> None:
        with self._lock:
            if sid is None:
                self._sessions.clear()
            else:
                self._sessions.pop(sid, None)

    def _local_get_or_create(
        self,
        sid: str,
        seed_messages: list[dict[str, str]] | None,
    ) -> SessionMemory:
        memory = self._local_get(sid)
        if memory is None:
            memory = _new_memory(seed_messages)
            self._local_put(sid, memory)
        return memory

    def _read_redis(self, sid: str) -> tuple[bool, SessionMemory | None]:
        """Return (hit, memory). Raises on Redis errors so caller can fall back."""
        key = self._key(sid)
        raw = self._redis.get(key)
        if raw is None:
            self._mark_redis_ok()
            return False, None
        memory = _decode_memory(raw)
        if memory is None:
            log.warning("Redis 会话数据损坏，按空会话处理: %s", sid)
            try:
                self._redis.delete(key)
            except Exception:  # noqa: BLE001 - 清理失败不阻断降级
                pass
            self._mark_redis_ok()
            return False, None
        try:
            self._redis.expire(key, self.ttl_seconds)
        except Exception as exc:  # noqa: BLE001
            self._mark_redis_failed(exc)
        else:
            self._mark_redis_ok()
        self._local_put(sid, memory)
        return True, memory

    def _write_redis(self, sid: str, memory: SessionMemory) -> None:
        self._redis.set(self._key(sid), _encode_memory(memory), ex=self.ttl_seconds)
        self._mark_redis_ok()

    def get_or_create(
        self,
        session_id: str,
        seed_messages: list[dict[str, str]] | None = None,
    ) -> SessionMemory:
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id 不能为空")

        if self._redis is not None and self._clock() >= self._redis_down_until:
            try:
                hit, memory = self._read_redis(sid)
            except Exception as exc:  # noqa: BLE001 - Redis 故障回退
                self._mark_redis_failed(exc)
            else:
                if hit and memory is not None:
                    return memory
                memory = _new_memory(seed_messages)
                try:
                    self._write_redis(sid, memory)
                except Exception as exc:  # noqa: BLE001
                    self._mark_redis_failed(exc)
                self._local_put(sid, memory)
                return memory

        return self._local_get_or_create(sid, seed_messages)

    def save(self, session_id: str, memory: SessionMemory) -> None:
        """Persist after a turn mutates the SessionMemory object."""
        sid = str(session_id or "").strip()
        if not sid or memory is None:
            return
        self._local_put(sid, memory)
        if self._redis is not None and self._clock() >= self._redis_down_until:
            try:
                self._write_redis(sid, memory)
            except Exception as exc:  # noqa: BLE001
                self._mark_redis_failed(exc)

    def get(self, session_id: str) -> SessionMemory | None:
        sid = str(session_id or "")
        if not sid:
            return None
        if self._redis is not None and self._clock() >= self._redis_down_until:
            try:
                hit, memory = self._read_redis(sid)
            except Exception as exc:  # noqa: BLE001
                self._mark_redis_failed(exc)
            else:
                if not hit:
                    # Redis is authoritative: expired/deleted session must not
                    # be resurrected from the local mirror.
                    self._local_clear(sid)
                    return None
                return memory
        return self._local_get(sid)

    def clear(self, session_id: str | None = None) -> None:
        sid = str(session_id) if session_id is not None else None
        self._local_clear(sid)
        if self._redis is not None and self._clock() >= self._redis_down_until:
            try:
                if sid is None:
                    keys = list(self._redis.scan_iter(match=f"{self.key_prefix}*"))
                    if keys:
                        self._redis.delete(*keys)
                else:
                    self._redis.delete(self._key(sid))
                self._mark_redis_ok()
            except Exception as exc:  # noqa: BLE001
                self._mark_redis_failed(exc)

    def count(self) -> int:
        if self._redis is not None and self._clock() >= self._redis_down_until:
            try:
                total = sum(
                    1 for _ in self._redis.scan_iter(match=f"{self.key_prefix}*")
                )
                self._mark_redis_ok()
                return total
            except Exception as exc:  # noqa: BLE001
                self._mark_redis_failed(exc)
        with self._lock:
            return len(self._sessions)


def _env_int(name: str, default: int) -> int:
    raw = (get_env(name) or "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        log.warning("环境变量 %s 不是整数，使用默认值 %s", name, default)
        return default


def build_session_store() -> SessionMemoryStore:
    """Build the store from env; Redis is opt-in via SESSION_REDIS_URL."""
    ttl = _env_int("SESSION_TTL_SECONDS", DEFAULT_TTL_SECONDS)
    max_sessions = _env_int("SESSION_MAX_ITEMS", DEFAULT_MAX_SESSIONS)
    url = (get_env("SESSION_REDIS_URL") or "").strip()
    client = None
    if url:
        try:
            import redis

            client = redis.Redis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
        except Exception as exc:  # noqa: BLE001 - 配置/依赖失败回退内存
            log.warning("Redis 会话存储初始化失败，回退进程内存储: %s", exc)
            client = None
    return SessionMemoryStore(
        max_sessions=max_sessions,
        redis_client=client,
        ttl_seconds=ttl,
    )
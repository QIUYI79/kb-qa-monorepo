"""Small in-process TTL/LRU cache for kb-qa retrieval results.

Only retrieval hits are cached (never LLM answers). Keys include tenant,
question, top_k and normalized filters so two tenants or filter sets can never
share an entry. Documents upload/delete/ingest call ``invalidate_retrieval_cache``;
the TTL bounds cross-process staleness (API and Celery worker have separate
memory).
"""
from __future__ import annotations

import copy
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Callable

DEFAULT_TTL_SECONDS = 60.0
DEFAULT_MAX_ENTRIES = 256


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def cache_ttl_seconds() -> float:
    if (os.getenv("RETRIEVAL_CACHE_ENABLED", "1") or "1").strip() == "0":
        return 0.0
    return max(0.0, _env_float("RETRIEVAL_CACHE_TTL", DEFAULT_TTL_SECONDS))


def cache_max_entries() -> int:
    return max(1, _env_int("RETRIEVAL_CACHE_MAXSIZE", DEFAULT_MAX_ENTRIES))


def make_cache_key(tenant_id: str, question: str, top_k: int,
                   filters: dict | None = None):
    norm_filters = tuple(sorted(
        (str(k), str(v)) for k, v in (filters or {}).items()
        if v is not None
    ))
    return (str(tenant_id), str(question).strip(), int(top_k), norm_filters)


class RetrievalCache:
    """Thread-safe TTL + LRU cache with light stats for tests/trace."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._sets = 0
        self._evictions = 0
        self._expirations = 0
        self._invalidations = 0

    def get(self, key: Any) -> Any | None:
        if cache_ttl_seconds() <= 0:
            return None
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self._misses += 1
                return None
            expires_at, value = item
            if expires_at <= self._clock():
                self._data.pop(key, None)
                self._expirations += 1
                self._misses += 1
                return None
            self._data.move_to_end(key)
            self._hits += 1
            return copy.deepcopy(value)

    def set(self, key: Any, value: Any) -> None:
        ttl = cache_ttl_seconds()
        if ttl <= 0:
            return
        expires_at = self._clock() + ttl
        max_entries = cache_max_entries()
        with self._lock:
            self._data[key] = (expires_at, copy.deepcopy(value))
            self._data.move_to_end(key)
            while len(self._data) > max_entries:
                self._data.popitem(last=False)
                self._evictions += 1
            self._sets += 1

    def invalidate_all(self) -> None:
        with self._lock:
            self._data.clear()
            self._invalidations += 1

    def clear_stats(self) -> None:
        with self._lock:
            self._hits = self._misses = self._sets = 0
            self._evictions = self._expirations = self._invalidations = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._data),
                "hits": self._hits,
                "misses": self._misses,
                "sets": self._sets,
                "evictions": self._evictions,
                "expirations": self._expirations,
                "invalidations": self._invalidations,
            }


retrieval_cache = RetrievalCache()


def invalidate_retrieval_cache() -> None:
    """Drop all cached retrieval hits (call on document ingest/delete/upload)."""
    retrieval_cache.invalidate_all()
"""Lightweight full-chain tracing for the Agent runtime.

Trace data model: one JSONL line per span.
Fields: trace_id, span_id, parent_id, name, kind, component, started_at,
duration_ms, status, error, input, output, attrs, session_id, user_id.

Design choices:
- Context is carried with contextvars, so async call chains and threadpool
  calls (anyio copies context) keep the same trace id.
- ``trace_span`` is a no-op when no trace context is active. That keeps unit
  tests and standalone retrieval scripts quiet; entry points
  (``run_rag_agent`` and HTTP middlewares) open a trace context explicitly.
- Writing a span never raises into business code.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .security import redact_obj, redact_secrets

log = logging.getLogger(__name__)

_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "agent_trace_id", default=None
)
_session_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "agent_session_id", default=None
)
_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "agent_user_id", default=None
)
_span_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "agent_span_id", default=None
)

DEFAULT_MAX_FIELD_CHARS = 60000


def new_trace_id() -> str:
    return "tr_" + uuid.uuid4().hex[:16]


def new_span_id() -> str:
    return "sp_" + uuid.uuid4().hex[:12]


def get_trace_id() -> str | None:
    return _trace_id.get()


def get_session_id() -> str | None:
    return _session_id.get()


def get_user_id() -> str | None:
    return _user_id.get()


def get_span_id() -> str | None:
    return _span_id.get()


def trace_enabled() -> bool:
    return os.getenv("TRACE_ENABLED", "1") != "0"


def trace_log_path() -> Path:
    raw = os.getenv("TRACE_LOG")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[4] / "logs" / "traces.jsonl"


@contextmanager
def trace_context(
    trace_id: str | None = None,
    *,
    session_id: str | None = None,
    user_id: str | None = None,
) -> Iterator[str]:
    """Activate a trace context for the duration of the block."""
    tid = trace_id or new_trace_id()
    t_token = _trace_id.set(tid)
    s_token = _session_id.set(session_id)
    u_token = _user_id.set(user_id)
    p_token = _span_id.set(None)
    try:
        yield tid
    finally:
        _span_id.reset(p_token)
        _user_id.reset(u_token)
        _session_id.reset(s_token)
        _trace_id.reset(t_token)


@contextmanager
def trace_identity(session_id: str | None = None,
                   user_id: str | None = None) -> Iterator[None]:
    """Override session/user inside an existing trace without resetting span."""
    s_token = _session_id.set(session_id) if session_id is not None else None
    u_token = _user_id.set(user_id) if user_id is not None else None
    try:
        yield
    finally:
        if u_token is not None:
            _user_id.reset(u_token)
        if s_token is not None:
            _session_id.reset(s_token)


def trace_headers() -> dict[str, str]:
    headers: dict[str, str] = {}
    if get_trace_id():
        headers["X-Trace-Id"] = get_trace_id() or ""
    if get_session_id():
        headers["X-Session-Id"] = get_session_id() or ""
    if get_user_id():
        headers["X-User-Id"] = get_user_id() or ""
    return headers


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _max_field_chars() -> int:
    raw = os.getenv("TRACE_MAX_CHARS", str(DEFAULT_MAX_FIELD_CHARS))
    try:
        return max(1000, int(raw))
    except ValueError:
        return DEFAULT_MAX_FIELD_CHARS


def _clip_json(value: Any) -> Any:
    if value is None:
        return None
    value = redact_obj(value)
    try:
        dumped = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        dumped = str(value)
    limit = _max_field_chars()
    if len(dumped) <= limit:
        return value if not isinstance(value, str) else value
    return {"_truncated": True, "preview": dumped[:limit]}


@dataclass
class SpanHandle:
    span_id: str
    trace_id: str | None
    parent_id: str | None
    name: str
    kind: str
    component: str
    started_at: str
    _started_perf: float
    input: Any = None
    output: Any = None
    attrs: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"
    error: str | None = None
    session_id: str | None = None
    user_id: str | None = None
    recording: bool = True
    duration_ms: float = 0.0

    def fail(self, error: str) -> None:
        self.status = "error"
        self.error = redact_secrets(str(error))[:1000]

    def as_record(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "name": self.name,
            "kind": self.kind,
            "component": self.component,
            "started_at": self.started_at,
            "duration_ms": round(self.duration_ms, 2),
            "status": self.status,
            "error": self.error,
            "input": _clip_json(self.input),
            "output": _clip_json(self.output),
            "attrs": _clip_json(self.attrs),
            "session_id": self.session_id,
            "user_id": self.user_id,
        }


def record_span(record: dict[str, Any], path: Path | None = None) -> None:
    if not trace_enabled():
        return
    try:
        target = path or trace_log_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001 - tracing must never break the request
        log.warning("写 trace 失败", exc_info=True)


@contextmanager
def trace_span(
    name: str,
    *,
    kind: str = "span",
    component: str = "agent_runtime",
    input: Any = None,
    output: Any = None,
    attrs: dict[str, Any] | None = None,
) -> Iterator[SpanHandle]:
    """Record one span. No-op (except running the block) outside a trace."""
    tid = get_trace_id()
    started = time.perf_counter()
    if tid is None:
        yield SpanHandle(
            span_id="", trace_id=None, parent_id=None, name=name, kind=kind,
            component=component, started_at=_iso_now(),
            _started_perf=started, input=input, output=output,
            attrs=dict(attrs or {}), recording=False,
        )
        return
    parent_id = get_span_id()
    handle = SpanHandle(
        span_id=new_span_id(),
        trace_id=tid,
        parent_id=parent_id,
        name=name,
        kind=kind,
        component=component,
        started_at=_iso_now(),
        _started_perf=started,
        input=input,
        output=output,
        attrs=dict(attrs or {}),
        session_id=get_session_id(),
        user_id=get_user_id(),
    )
    token = _span_id.set(handle.span_id)
    try:
        yield handle
    except BaseException as exc:
        handle.fail(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        handle.duration_ms = (time.perf_counter() - started) * 1000
        _span_id.reset(token)
        if handle.recording:
            record_span(handle.as_record())


def iter_spans(path: str | Path | None = None) -> Iterator[dict[str, Any]]:
    target = Path(path) if path else trace_log_path()
    if not target.exists():
        return
    with target.open("r", encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict):
                yield rec


def read_trace(trace_id: str, path: str | Path | None = None) -> list[dict[str, Any]]:
    spans = [s for s in iter_spans(path) if s.get("trace_id") == trace_id]
    spans.sort(key=lambda s: (s.get("started_at") or "", s.get("duration_ms") or 0))
    return spans


def trace_summary(spans: list[dict[str, Any]]) -> dict[str, Any]:
    if not spans:
        return {"spans": 0, "total_ms": 0.0, "errors": 0, "slowest": None,
                "llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
                "total_tokens": 0, "tools": 0}
    root = next((s for s in spans if s.get("parent_id") is None), None)
    starts: list[float] = []
    ends: list[float] = []
    for s in spans:
        try:
            start = datetime.fromisoformat(str(s.get("started_at") or "")).timestamp() * 1000
        except (TypeError, ValueError):
            continue
        starts.append(start)
        ends.append(start + float(s.get("duration_ms") or 0.0))
    total_ms = (max(ends) - min(starts)) if starts else float((root or spans[0]).get("duration_ms") or 0.0)
    slowest = max(spans, key=lambda s: float(s.get("duration_ms") or 0.0))
    errors = [s for s in spans if s.get("status") == "error"]
    llm = [s for s in spans if s.get("kind") == "llm"]
    prompt = sum(int((s.get("attrs") or {}).get("prompt_tokens") or 0) for s in llm)
    completion = sum(int((s.get("attrs") or {}).get("completion_tokens") or 0) for s in llm)
    return {
        "spans": len(spans),
        "total_ms": round(total_ms, 1),
        "errors": len(errors),
        "slowest": {
            "name": slowest.get("name"),
            "duration_ms": slowest.get("duration_ms"),
            "component": slowest.get("component"),
        },
        "llm_calls": len(llm),
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "tools": sum(1 for s in spans if s.get("kind") == "tool"),
    }
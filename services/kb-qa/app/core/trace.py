"""Lightweight request tracing for kb-qa (same JSONL schema as agent_runtime).

Context comes from X-Trace-Id / X-Session-Id / X-User-Id headers when a
business Agent calls kb-qa; otherwise a new trace id is generated. Spans are
appended to logs/traces.jsonl (override with TRACE_LOG) so the Agent side and
kb-qa side can be merged by trace_id into one waterfall.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from app.core.redact import redact_obj, redact_secrets

log = logging.getLogger(__name__)

_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "kbqa_trace_id", default=None
)
_session_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "kbqa_session_id", default=None
)
_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "kbqa_user_id", default=None
)
_span_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "kbqa_span_id", default=None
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


def trace_enabled() -> bool:
    return os.getenv("TRACE_ENABLED", "1") != "0"


def trace_log_path() -> Path:
    raw = os.getenv("TRACE_LOG")
    if raw:
        return Path(raw)
    # trace.py -> core -> app -> kb-qa -> services -> repo root
    return Path(__file__).resolve().parents[4] / "logs" / "traces.jsonl"


@contextmanager
def trace_context(
    trace_id: str | None = None,
    *,
    session_id: str | None = None,
    user_id: str | None = None,
) -> Iterator[str]:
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
        return value
    return {"_truncated": True, "preview": dumped[:limit]}


class SpanHandle:
    def __init__(self, *, span_id: str, trace_id: str | None,
                 parent_id: str | None, name: str, kind: str,
                 component: str, input: Any = None,
                 attrs: dict[str, Any] | None = None,
                 recording: bool = True) -> None:
        self.span_id = span_id
        self.trace_id = trace_id
        self.parent_id = parent_id
        self.name = name
        self.kind = kind
        self.component = component
        self.started_at = _iso_now()
        self._started_perf = time.perf_counter()
        self.duration_ms = 0.0
        self.input = input
        self.output: Any = None
        self.attrs: dict[str, Any] = dict(attrs or {})
        self.status = "ok"
        self.error: str | None = None
        self.session_id = get_session_id()
        self.user_id = get_user_id()
        self.recording = recording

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
    except Exception:  # noqa: BLE001
        log.warning("写 trace 失败", exc_info=True)


@contextmanager
def trace_span(
    name: str,
    *,
    kind: str = "span",
    component: str = "kb-qa",
    input: Any = None,
    output: Any = None,
    attrs: dict[str, Any] | None = None,
) -> Iterator[SpanHandle]:
    tid = get_trace_id()
    if tid is None:
        yield SpanHandle(span_id="", trace_id=None, parent_id=None, name=name,
                         kind=kind, component=component, input=input,
                         attrs=attrs, recording=False)
        return
    handle = SpanHandle(
        span_id=new_span_id(),
        trace_id=tid,
        parent_id=_span_id.get(),
        name=name,
        kind=kind,
        component=component,
        input=input,
        attrs=attrs,
    )
    if output is not None:
        handle.output = output
    token = _span_id.set(handle.span_id)
    try:
        yield handle
    except BaseException as exc:
        handle.fail(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        handle.duration_ms = (time.perf_counter() - handle._started_perf) * 1000
        _span_id.reset(token)
        if handle.recording:
            record_span(handle.as_record())


def install_trace_middleware(app) -> None:
    """Attach HTTP middleware that bridges incoming trace headers to spans."""
    @app.middleware("http")
    async def trace_middleware(request, call_next):  # pragma: no cover - thin wrapper
        trace_id = request.headers.get("X-Trace-Id") or new_trace_id()
        session_id = request.headers.get("X-Session-Id")
        user_id = request.headers.get("X-User-Id")
        with trace_context(trace_id, session_id=session_id, user_id=user_id):
            with trace_span(
                "http.request",
                kind="http",
                component="kb-qa",
                input={"method": request.method, "path": request.url.path},
                attrs={"method": request.method, "path": request.url.path},
            ) as span:
                try:
                    response = await call_next(request)
                except Exception as exc:
                    span.fail(f"{type(exc).__name__}: {exc}")
                    raise
                span.attrs["status_code"] = response.status_code
                span.output = {"status_code": response.status_code}
                response.headers["X-Trace-Id"] = trace_id
                return response
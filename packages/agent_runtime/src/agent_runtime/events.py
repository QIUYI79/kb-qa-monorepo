"""Minimal in-process event bus for streaming Agent progress.

This is intentionally not a message broker: one bus belongs to one run (or one
SSE connection), subscribers are in-process asyncio queues, and events are
best-effort hints for the UI. The authoritative result is still returned by
``run_rag_agent`` and persisted in traces.

Event types used by the runtime:
- ``thinking``: a decide step starts (or fast-path routing starts)
- ``tool_call``: the runtime is about to execute a tool
- ``tool_result``: the tool returned (``ok=True``) or failed (``ok=False``)
- ``error``: decide failed / stream-level exception
- ``final``: terminal answer payload; the stream closes after this
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentEvent:
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    step: int = 0
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "step": self.step,
            "ts": self.ts,
            "data": self.data,
        }


class EventBus:
    """Synchronous publish + async queue subscribe with a close sentinel."""

    def __init__(self) -> None:
        self._subscribers: list[asyncio.Queue[AgentEvent | None]] = []
        self._closed = False
        self.events: list[AgentEvent] = []

    def subscribe(self) -> asyncio.Queue[AgentEvent | None]:
        queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue()
        if self._closed:
            queue.put_nowait(None)
        else:
            self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[AgentEvent | None]) -> None:
        try:
            self._subscribers.remove(queue)
        except ValueError:
            pass

    def publish(
        self,
        event_type: str,
        data: dict[str, Any] | None = None,
        *,
        step: int = 0,
    ) -> AgentEvent:
        event = AgentEvent(type=event_type, data=dict(data or {}), step=step)
        self.events.append(event)
        for queue in list(self._subscribers):
            queue.put_nowait(event)
        return event

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for queue in list(self._subscribers):
            queue.put_nowait(None)
        self._subscribers.clear()

    @property
    def closed(self) -> bool:
        return self._closed


def encode_sse(event: AgentEvent) -> str:
    """Serialize one event as Server-Sent Events (``event`` + ``data``)."""
    payload = json.dumps(event.to_dict(), ensure_ascii=False, default=str)
    return f"event: {event.type}\ndata: {payload}\n\n"
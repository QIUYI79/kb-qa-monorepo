"""In-process session memory store for the interview_agent HTTP service.

第六章之前先解决“HTTP 服务没挂 memory”的缺口：按 session_id 维护一份
``SessionMemory``，同一会话后续轮次由服务端记忆提供 history，不再依赖
前端每次把完整历史传回来。进程内存储只适用于单实例 Demo；第十章会替换为
带 TTL 的 Redis 存储（Redis 不可用时仍可回退到这里）。
"""
from __future__ import annotations

from collections import OrderedDict
from threading import Lock

from agent_runtime.memory import SessionMemory


class SessionMemoryStore:
    def __init__(self, max_sessions: int = 256) -> None:
        self.max_sessions = max(1, int(max_sessions))
        self._sessions: OrderedDict[str, SessionMemory] = OrderedDict()
        self._lock = Lock()

    def get_or_create(
        self,
        session_id: str,
        seed_messages: list[dict[str, str]] | None = None,
    ) -> SessionMemory:
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id 不能为空")
        with self._lock:
            memory = self._sessions.get(sid)
            if memory is None:
                memory = SessionMemory()
                for item in seed_messages or []:
                    role = str(item.get("role") or "user")
                    content = str(item.get("content") or "")
                    if content.strip():
                        memory.append(role, content)
                self._sessions[sid] = memory
            else:
                self._sessions.move_to_end(sid)
            while len(self._sessions) > self.max_sessions:
                self._sessions.popitem(last=False)
            return memory

    def get(self, session_id: str) -> SessionMemory | None:
        with self._lock:
            memory = self._sessions.get(str(session_id or ""))
            if memory is not None:
                self._sessions.move_to_end(str(session_id))
            return memory

    def clear(self, session_id: str | None = None) -> None:
        with self._lock:
            if session_id is None:
                self._sessions.clear()
            else:
                self._sessions.pop(str(session_id), None)

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)
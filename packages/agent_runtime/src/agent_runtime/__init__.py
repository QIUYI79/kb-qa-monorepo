"""Reusable Agent runtime.

This package must not import ``app`` from kb-qa and must not depend on Chroma,
SQLAlchemy, or any vector-store implementation. All knowledge access goes
through :class:`agent_runtime.kbqa_client.KbqaClient`.
"""

from .events import AgentEvent, EventBus
from .kbqa_client import KbqaClient
from .runner import AgentResult, run_rag_agent
from .runtime import AgentRuntime, AgentState, Tool, ToolRegistry

__all__ = [
    "AgentEvent",
    "AgentResult",
    "AgentRuntime",
    "AgentState",
    "EventBus",
    "KbqaClient",
    "Tool",
    "ToolRegistry",
    "run_rag_agent",
]
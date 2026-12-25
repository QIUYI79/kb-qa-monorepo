import asyncio
import json

import httpx
import pytest

from agent_runtime.errors import (
    MANUAL,
    NON_RETRYABLE,
    RETRYABLE,
    classify_error,
    describe_error,
)
from agent_runtime.observability import trace_context
from agent_runtime.runtime import Tool, ToolRegistry
from pydantic import BaseModel, ConfigDict


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


def test_classify_error_covers_status_timeout_and_format():
    assert classify_error(429) == RETRYABLE
    assert classify_error(503) == RETRYABLE
    assert classify_error(400) == NON_RETRYABLE
    assert classify_error(401) == MANUAL
    assert classify_error(403) == MANUAL
    assert classify_error(status=422) == NON_RETRYABLE
    assert classify_error(httpx.ReadTimeout("timeout")) == RETRYABLE
    assert classify_error(TimeoutError("超时")) == RETRYABLE
    assert classify_error(json.JSONDecodeError("bad", "x", 0)) == NON_RETRYABLE
    assert classify_error(ValueError("格式错误")) == NON_RETRYABLE
    assert classify_error(RuntimeError("LLM 请求失败 429: rate limit")) == RETRYABLE
    assert classify_error(RuntimeError("LLM 请求失败 400: bad request")) == NON_RETRYABLE
    assert classify_error(RuntimeError("完全未知的问题")) == MANUAL


def test_describe_error_truncates_message():
    info = describe_error(ValueError("x" * 500))
    assert info["category"] == NON_RETRYABLE
    assert info["type"] == "ValueError"
    assert len(info["message"]) == 200


def test_tool_errors_carry_classification_suffix():
    reg = ToolRegistry()

    async def bad(args: dict) -> dict:
        raise ValueError("参数格式不对")

    reg.register(Tool("bad", "失败工具", {"type": "object"}, bad))
    assert "[non_retryable]" in asyncio.run(reg.call("missing", {}))
    assert "[non_retryable]" in asyncio.run(reg.call("bad", {"x": 1}))

    model_tool = Tool(
        "calc", "整数工具", {"type": "object"}, bad, args_model=_Args,
    )
    reg.register(model_tool)
    out = asyncio.run(reg.call("calc", {"value": 1, "tenant_id": "2"}))
    assert "参数校验失败" in out and "[non_retryable]" in out


def test_tool_timeout_uses_env_and_marks_retryable(monkeypatch):
    reg = ToolRegistry()

    async def slow(**kwargs) -> dict:
        await asyncio.sleep(0.2)
        return {"ok": True}

    reg.register(Tool("slow", "慢工具", {"type": "object"}, slow))
    monkeypatch.setenv("TOOL_TIMEOUT", "0.02")
    out = asyncio.run(reg.call("slow", {}))
    assert "超时" in out and "[retryable]" in out


def test_tool_failure_is_recorded_in_trace_with_error_category(monkeypatch, tmp_path):
    trace_log = tmp_path / "traces.jsonl"
    monkeypatch.setenv("TRACE_LOG", str(trace_log))
    reg = ToolRegistry()

    async def boom(**kwargs) -> dict:
        raise RuntimeError("下游超时")

    reg.register(Tool("boom", "异常工具", {"type": "object"}, boom))
    with trace_context("tr_err"):
        out = asyncio.run(reg.call("boom", {}))
    assert "[retryable]" in out
    rows = [json.loads(x) for x in trace_log.read_text(encoding="utf-8").splitlines()]
    tool_span = next(r for r in rows if r["name"] == "tool.boom")
    assert tool_span["status"] == "error"
    assert tool_span["attrs"]["error_category"] == RETRYABLE
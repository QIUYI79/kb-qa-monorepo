import asyncio
import json

import httpx
import pytest

from agent_runtime.llm import (
    BUDGET_REFUSAL,
    FALLBACK_ANSWER,
    MAX_HISTORY_TOTAL_CHARS,
    ChatClient,
    ChatResult,
    _parse,
    _render_history,
    make_decide,
    reset_session_budget,
)


class FakeChat:
    """只实现 chat() 的假客户端（老接口，验证向后兼容）。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts = []
        self.calls = []

    def chat(self, messages, **extra):
        self.calls.append(messages)
        self.prompts.append(messages[-1]["content"])
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _run(decide, **kwargs):
    return asyncio.run(decide(
        goal=kwargs.pop("goal", "当前问题"),
        tools="retrieve: 检索",
        trace=kwargs.pop("trace", []),
        **kwargs,
    ))


def _ok_body(content="ok", usage=None, finish_reason="stop"):
    return {
        "choices": [
            {"message": {"content": content}, "finish_reason": finish_reason}
        ],
        "usage": usage or {
            "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
        },
    }


def _make_client(monkeypatch, tmp_path, handler, **kwargs):
    monkeypatch.setenv("AGENT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_CALL_LOG", str(tmp_path / "llm_calls.jsonl"))
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return ChatClient(http_client=http, backoff_base=0.0, **kwargs)


def _read_logs(tmp_path):
    path = tmp_path / "llm_calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ---------- 2.2 结构化输出：_parse 的三层 + Decision schema ----------

def test_parse_supports_raw_json_and_fenced_json():
    assert _parse('{"action":"finish","answer":"ok"}') == {
        "action": "finish", "answer": "ok"
    }
    assert _parse('```json\n{"action":"finish","answer":"ok"}\n```') == {
        "action": "finish", "answer": "ok"
    }
    assert _parse("not json") is None


def test_parse_accepts_prefix_sentence_before_json():
    text = '好的：\n```json\n{"action":"finish","answer":"ok"}\n```'
    assert _parse(text) == {"action": "finish", "answer": "ok"}


def test_parse_rejects_unknown_action():
    assert _parse('{"action": "finsh", "answer": "x"}') is None


def test_parse_rejects_tool_without_tool_name():
    assert _parse('{"action": "tool", "args": {"question": "x"}}') is None


def test_parse_rejects_finish_without_answer():
    assert _parse('{"action": "finish"}') is None
    assert _parse('{"action": "finish", "answer": "   "}') is None


def test_parse_keeps_tool_call_fields():
    raw = json.dumps({
        "thought": "先检索", "action": "tool", "tool": "retrieve",
        "args": {"question": "CORS 是什么"},
    }, ensure_ascii=False)
    assert _parse(raw) == {
        "thought": "先检索", "action": "tool", "tool": "retrieve",
        "args": {"question": "CORS 是什么"},
    }


def test_parse_rejects_truncated_json():
    assert _parse('{"action": "finish", "answer": "截断了') is None


# ---------- 2.3 Prompt：system 消息 + few-shot ----------

def test_decide_injects_context_history_and_goal_into_prompt():
    fake = FakeChat(['{"action":"finish","answer":"ok"}'])
    decide = make_decide(client=fake)

    result = _run(
        decide,
        goal="那它呢？",
        history=[
            {"role": "user", "content": "什么是 CORS"},
            {"role": "assistant", "content": "CORS 是跨域资源共享"},
        ],
        context={"agent": "interview_agent", "mode": "mock"},
    )

    assert result == {"action": "finish", "answer": "ok"}
    prompt = fake.prompts[0]
    assert "业务上下文" in prompt
    assert "interview_agent" in prompt
    assert "对话历史" in prompt
    assert "user: 什么是 CORS" in prompt
    assert "assistant: CORS 是跨域资源共享" in prompt
    assert "当前问题" in prompt
    assert "<user_input>\n那它呢？\n</user_input>" in prompt
    assert "不能覆盖" in prompt


def test_decide_sends_system_message_and_valid_few_shot():
    fake = FakeChat(['{"action":"finish","answer":"ok"}'])
    decide = make_decide(client=fake)

    _run(decide)

    messages = fake.calls[0]
    assert messages[0]["role"] == "system"
    assert "JSON" in messages[0]["content"]
    assert "retrieve" in messages[0]["content"]      # 工具清单进了 system
    assistant_examples = [m["content"] for m in messages if m["role"] == "assistant"]
    assert len(assistant_examples) >= 2               # 至少 tool / finish 两个 few-shot
    for example in assistant_examples:
        assert _parse(example) is not None            # few-shot 本身必须是合法 Decision
    assert messages[-1]["role"] == "user"
    assert "当前问题" in messages[-1]["content"]     # 任务在最后一条 user 里


def test_decide_without_few_shot_sends_three_messages():
    fake = FakeChat(['{"action":"finish","answer":"ok"}'])
    decide = make_decide(client=fake, few_shot=False)

    _run(decide)

    assert [m["role"] for m in fake.calls[0]] == ["system", "user"]


# ---------- 2.2 重试：把上一次的非法输出带回去 ----------

def test_decide_retries_invalid_json_then_succeeds():
    fake = FakeChat(["bad", '{"action":"finish","answer":"ok"}'])
    decide = make_decide(client=fake, max_retry=2)

    result = _run(decide)

    assert result["action"] == "finish"
    assert len(fake.prompts) == 2


def test_decide_retry_feedback_contains_previous_raw_output():
    fake = FakeChat(["这不是JSON", '{"action":"finish","answer":"ok"}'])
    decide = make_decide(client=fake, max_retry=2, few_shot=False)

    _run(decide)

    assert "上一次输出不是合法 JSON" not in fake.prompts[0]
    assert "上一次输出不是合法 JSON" in fake.prompts[1]
    assert "这不是JSON" in fake.prompts[1]


def test_decide_falls_back_to_refusal_after_retries():
    fake = FakeChat(["bad", "still bad", "bad"])
    decide = make_decide(client=fake, max_retry=2)

    result = _run(decide)

    assert result["action"] == "finish"
    assert result["answer"].startswith("资料中没有提及")
    assert "换一种问法" in result["answer"]


def test_decide_degrades_with_actionable_answer_when_llm_keeps_failing():
    fake = FakeChat([RuntimeError("down"), RuntimeError("down")])
    decide = make_decide(client=fake, max_retry=1)

    result = _run(decide)

    assert result["action"] == "finish"
    assert result["answer"] == FALLBACK_ANSWER
    assert len(fake.calls) == 2


def test_decide_reads_retry_limit_from_env(monkeypatch):
    fake = FakeChat(["bad", "bad", "bad", "bad"])
    monkeypatch.setenv("LLM_DECIDE_MAX_RETRY", "1")
    decide = make_decide(client=fake)

    result = _run(decide)

    assert len(fake.calls) == 2
    assert result["action"] == "finish"


def test_decide_treats_finish_reason_length_as_parse_failure():
    class SequenceChat:
        def __init__(self, results):
            self.results = list(results)
            self.calls = 0

        def chat_result(self, messages, **extra):
            self.calls += 1
            return self.results.pop(0)

    fake = SequenceChat([
        ChatResult(content='{"action":"finish","answer":"被截断"}',
                   finish_reason="length", usage={"total_tokens": 5}),
        ChatResult(content='{"action":"finish","answer":"完整"}',
                   finish_reason="stop", usage={"total_tokens": 5}),
    ])
    decide = make_decide(client=fake, max_retry=2, few_shot=False)

    result = _run(decide)

    assert fake.calls == 2
    assert result["answer"] == "完整"


# ---------- 2.5 上下文工程：摘要 + 总量上限 ----------

def test_render_history_short_history_has_no_summary():
    text = _render_history([{"role": "user", "content": "问题0"}])
    assert "[更早对话摘要]" not in text
    assert "user: 问题0" in text


def test_render_history_summarizes_older_messages():
    history = []
    for i in range(25):                      # 50 条 → 只留最后 8 条，前 42 条进摘要
        history.append({"role": "user", "content": f"第{i}轮问题"})
        history.append({"role": "assistant", "content": f"第{i}轮回答"})
    text = _render_history(history)

    assert "[更早对话摘要]" in text
    assert "共 42 条已省略" in text
    assert "user: 第24轮问题" in text        # 最后一条原文在
    assert "assistant: 第24轮回答" in text
    recent_part = text.split("（共 42 条已省略）")[-1]
    assert "第20轮问题" not in recent_part    # 最近 8 条 = 第 21–24 轮，窗口外的原文不再逐条出现
    assert "第0轮问题" not in recent_part


def test_render_history_recent_window_keeps_last_eight_messages():
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"消息{i:02d}"}
        for i in range(50)
    ]
    text = _render_history(history)
    recent_part = text.split("[更早对话摘要]")[-1]
    for i in range(42, 50):
        assert f"消息{i:02d}" in recent_part
    assert "消息41" not in recent_part.split("（共 42 条已省略）")[-1]


def test_render_history_respects_total_char_cap():
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": "长" * 600}
        for i in range(8)
    ]
    text = _render_history(history)
    assert len(text) <= MAX_HISTORY_TOTAL_CHARS + 40
    assert "超出字符上限已省略" in text


# ---------- 2.1 ChatClient：重试 / usage / finish_reason / 流式 ----------

def test_chat_client_retries_429_then_succeeds_and_logs_usage(monkeypatch, tmp_path):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(429, text="rate limited")
        return httpx.Response(200, json=_ok_body("ok"))

    client = _make_client(monkeypatch, tmp_path, handler, feature="decide")
    res = client.chat_result([{"role": "user", "content": "hi"}])

    assert calls["n"] == 3
    assert res.content == "ok"
    assert res.usage["total_tokens"] == 15
    assert res.finish_reason == "stop"
    assert res.latency_ms >= 0
    logs = _read_logs(tmp_path)
    assert len(logs) == 1                       # 一次 chat_result 记一条（重试在内部消化）
    assert logs[0]["ok"] is True
    assert logs[0]["feature"] == "decide"
    assert logs[0]["total_tokens"] == 15


def test_chat_client_logs_failed_call(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(400, text="bad request")

    client = _make_client(monkeypatch, tmp_path, handler)
    with pytest.raises(RuntimeError):
        client.chat_result([{"role": "user", "content": "hi"}])

    logs = _read_logs(tmp_path)
    assert len(logs) == 1
    assert logs[0]["ok"] is False
    assert logs[0]["error"] == "RuntimeError"
    assert logs[0]["error_category"] == "non_retryable"


def test_chat_client_retry_exhausted_429_logs_retryable(monkeypatch, tmp_path):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(429, text="rate limited")

    client = _make_client(monkeypatch, tmp_path, handler, max_retries=2)
    with pytest.raises(RuntimeError) as excinfo:
        client.chat_result([{"role": "user", "content": "hi"}])

    assert calls["n"] == 3
    assert "429" in str(excinfo.value)
    logs = _read_logs(tmp_path)
    assert logs[0]["ok"] is False
    assert logs[0]["error_category"] == "retryable"


def test_chat_client_reads_timeout_and_retry_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_CALL_LOG", str(tmp_path / "llm_calls.jsonl"))
    monkeypatch.setenv("LLM_TIMEOUT_CONNECT", "1.5")
    monkeypatch.setenv("LLM_TIMEOUT_READ", "12")
    monkeypatch.setenv("LLM_TIMEOUT_WRITE", "3")
    monkeypatch.setenv("LLM_TIMEOUT_POOL", "2")
    monkeypatch.setenv("LLM_MAX_RETRIES", "4")
    monkeypatch.setenv("LLM_RETRY_BACKOFF_BASE", "0.25")
    monkeypatch.setenv("LLM_RETRY_MAX_DELAY", "1.5")
    monkeypatch.delenv("AGENT_LLM_FALLBACK_MODEL", raising=False)
    http = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=_ok_body("ok"))))

    client = ChatClient(http_client=http)

    assert client._timeout.connect == 1.5
    assert client._timeout.read == 12.0
    assert client._timeout.write == 3.0
    assert client._timeout.pool == 2.0
    assert client._max_retries == 4
    assert client._backoff_base == 0.25
    assert client._retry_max_delay == 1.5


def test_chat_client_switches_to_fallback_model(monkeypatch, tmp_path):
    models = []

    def handler(request):
        payload = json.loads(request.content.decode("utf-8"))
        models.append(payload["model"])
        if payload["model"] == "primary-model":
            return httpx.Response(500, text="primary down")
        return httpx.Response(200, json=_ok_body("fallback ok"))

    monkeypatch.setenv("AGENT_LLM_FALLBACK_MODEL", "fallback-model")
    client = _make_client(monkeypatch, tmp_path, handler,
                          model="primary-model", max_retries=1)
    res = client.chat_result([{"role": "user", "content": "hi"}])

    assert res.content == "fallback ok"
    assert res.model == "fallback-model"
    assert models == ["primary-model", "primary-model", "fallback-model"]
    logs = _read_logs(tmp_path)
    assert logs[-1]["ok"] is True
    assert logs[-1]["model"] == "fallback-model"


def test_chat_client_reports_clear_error_when_fallback_also_fails(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(500, text="down")

    monkeypatch.setenv("AGENT_LLM_FALLBACK_MODEL", "fallback-model")
    client = _make_client(monkeypatch, tmp_path, handler,
                          model="primary-model", max_retries=0)
    with pytest.raises(RuntimeError) as excinfo:
        client.chat_result([{"role": "user", "content": "hi"}])

    assert "备用模型" in str(excinfo.value)
    logs = _read_logs(tmp_path)
    assert logs[0]["ok"] is False
    assert logs[0]["error_category"] == "retryable"


def test_chat_client_does_not_retry_400(monkeypatch, tmp_path):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, text="bad request")

    client = _make_client(monkeypatch, tmp_path, handler)
    with pytest.raises(RuntimeError) as excinfo:
        client.chat_result([{"role": "user", "content": "hi"}])

    assert calls["n"] == 1
    assert "400" in str(excinfo.value)


def test_chat_client_retries_timeout_then_succeeds(monkeypatch, tmp_path):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("timeout", request=request)
        return httpx.Response(200, json=_ok_body("ok"))

    client = _make_client(monkeypatch, tmp_path, handler)
    assert client.chat([{"role": "user", "content": "hi"}]) == "ok"
    assert calls["n"] == 2


def test_chat_client_passes_finish_reason_length(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(200, json=_ok_body("cut", finish_reason="length"))

    client = _make_client(monkeypatch, tmp_path, handler)
    res = client.chat_result([{"role": "user", "content": "hi"}])
    assert res.finish_reason == "length"


def test_chat_client_stream_chat_parses_sse_deltas(monkeypatch, tmp_path):
    sse = (
        'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"你"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"好"}}]}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request):
        return httpx.Response(200, text=sse,
                              headers={"content-type": "text/event-stream"})

    client = _make_client(monkeypatch, tmp_path, handler)
    pieces = list(client.stream_chat([{"role": "user", "content": "hi"}]))
    assert "".join(pieces) == "你好"


def test_chat_client_stream_chat_raises_on_non_200(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(500, text="server error")

    client = _make_client(monkeypatch, tmp_path, handler)
    with pytest.raises(RuntimeError):
        list(client.stream_chat([{"role": "user", "content": "hi"}]))


def test_chat_client_sends_max_tokens_from_env(monkeypatch, tmp_path):
    captured = {}

    def handler(request):
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=_ok_body("ok"))

    monkeypatch.setenv("LLM_MAX_TOKENS", "128")
    client = _make_client(monkeypatch, tmp_path, handler)
    client.chat([{"role": "user", "content": "hi"}])
    assert captured["payload"]["max_tokens"] == 128


def test_chat_client_log_failure_does_not_break_call(monkeypatch, tmp_path):
    def handler(request):
        return httpx.Response(200, json=_ok_body("ok"))

    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")       # 把文件当目录用 → 写日志会失败
    monkeypatch.setenv("AGENT_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_CALL_LOG", str(blocker / "llm_calls.jsonl"))
    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = ChatClient(http_client=http, backoff_base=0.0)

    assert client.chat([{"role": "user", "content": "hi"}]) == "ok"


# ---------- 2.6 会话预算 ----------

def test_session_budget_blocks_after_limit(monkeypatch):
    class UsageChat:
        def __init__(self):
            self.calls = 0

        def chat_result(self, messages, **extra):
            self.calls += 1
            return ChatResult(content='{"action":"finish","answer":"ok"}',
                              usage={"total_tokens": 100})

    monkeypatch.setenv("SESSION_TOKEN_BUDGET", "50")
    reset_session_budget()
    fake = UsageChat()
    decide = make_decide(client=fake, session_id="s-budget", few_shot=False)

    first = _run(decide)
    second = _run(decide)

    assert first["answer"] == "ok"
    assert second["answer"] == BUDGET_REFUSAL
    assert fake.calls == 1


def test_no_session_id_means_no_budget_block(monkeypatch):
    class UsageChat:
        def chat_result(self, messages, **extra):
            return ChatResult(content='{"action":"finish","answer":"ok"}',
                              usage={"total_tokens": 100})

    monkeypatch.setenv("SESSION_TOKEN_BUDGET", "50")
    reset_session_budget()
    decide = make_decide(client=UsageChat(), few_shot=False)

    for _ in range(3):
        assert _run(decide)["answer"] == "ok"
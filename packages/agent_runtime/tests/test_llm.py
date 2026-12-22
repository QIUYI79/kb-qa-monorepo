import asyncio

from agent_runtime.llm import _parse, make_decide


class FakeChat:
    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts = []

    def chat(self, messages, **extra):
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


def test_parse_supports_raw_json_and_fenced_json():
    assert _parse('{"action":"finish","answer":"ok"}') == {
        "action": "finish", "answer": "ok"
    }
    assert _parse('```json\n{"action":"finish","answer":"ok"}\n```') == {
        "action": "finish", "answer": "ok"
    }
    assert _parse("not json") is None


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
    assert "当前问题：那它呢？" in prompt


def test_decide_retries_invalid_json_then_succeeds():
    fake = FakeChat(["bad", '{"action":"finish","answer":"ok"}'])
    decide = make_decide(client=fake, max_retry=2)

    result = _run(decide)

    assert result["action"] == "finish"
    assert len(fake.prompts) == 2


def test_decide_falls_back_to_refusal_after_retries():
    fake = FakeChat(["bad", "still bad", "bad"])
    decide = make_decide(client=fake, max_retry=2)

    result = _run(decide)

    assert result["action"] == "finish"
    assert result["answer"] == "资料中没有提及"
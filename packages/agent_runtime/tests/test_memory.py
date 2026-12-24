import asyncio

from agent_runtime import runner
from agent_runtime.memory import (
    LongTermMemory,
    SessionMemory,
    is_sensitive,
)


def test_session_memory_compresses_old_messages_into_summary():
    mem = SessionMemory(max_messages=3, max_total_chars=500, summary_item_chars=10)
    for i in range(6):
        mem.append("user" if i % 2 == 0 else "assistant", f"第{i}条消息内容")
    assert len(mem.messages) <= 3
    assert "[更早对话摘要]" in mem.to_messages()[0]["content"]
    assert "第0条消息" in mem.summary
    assert all("第0条消息" not in m["content"] for m in mem.messages)


def test_long_term_memory_persists_isolated_and_filters_sensitive(tmp_path):
    path = tmp_path / "memory.json"
    mem = LongTermMemory(path)
    assert mem.remember("u1", "target_city", "杭州", kind="preference")
    assert mem.remember("u1", "target_role", "AI 应用开发实习")
    assert mem.remember("u2", "target_city", "上海")
    assert not mem.remember("u1", "password", "abc12345")
    assert not mem.remember("u1", "api_key", "sk-1234567890abcdef")
    assert not mem.remember("u1", "note", "我的 token 是 abcdef")

    reloaded = LongTermMemory(path)
    assert [x["value"] for x in reloaded.all("u1")] == ["AI 应用开发实习", "杭州"] or \
        {x["key"] for x in reloaded.all("u1")} == {"target_city", "target_role"}
    assert reloaded.recall("u2")[0]["value"] == "上海"
    assert all(x["value"] != "abc12345" for x in reloaded.all("u1"))
    assert reloaded.recall("u1", "我给你说过杭州")[0]["key"] == "target_city"

    # 同 key 覆盖而不是追加
    assert reloaded.remember("u1", "target_city", "上海")
    assert len([x for x in LongTermMemory(path).all("u1")
                if x["key"] == "target_city"]) == 1
    assert LongTermMemory(path).recall("u1", "上海")[0]["value"] == "上海"
    assert is_sensitive("密码：123")
    assert not is_sensitive("目标城市是杭州")


class FakeKbqaClient:
    def __init__(self, base_url=None, token=None):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def retrieve(self, question, top_k=3):
        return {"hits": [{
            "chunk_id": "1:10:0", "text": "CORS content", "score": 0.25,
        }]}


def test_runner_injects_long_term_memory_and_writes_session_memory(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "KbqaClient", FakeKbqaClient)
    ltm = LongTermMemory(tmp_path / "mem.json")
    ltm.remember("u1", "target_city", "杭州", kind="preference")
    session = SessionMemory()
    seen = {}

    async def decide(**kwargs):
        seen.update(kwargs)
        if not kwargs["trace"]:
            return {"action": "tool", "tool": "retrieve", "args": {"question": "CORS"}}
        return {"action": "finish", "answer": "CORS 是跨域资源共享。[1]"}

    result = asyncio.run(runner.run_rag_agent(
        "CORS 是什么", "jwt", decide_fn=decide, enable_fast_path=False,
        session_memory=session, long_term_memory=ltm, user_id="u1",
    ))
    assert not result.refused
    assert seen["context"]["long_term_memory"][0]["value"] == "杭州"
    assert [m["role"] for m in session.messages] == ["user", "assistant"]
    assert session.messages[0]["content"] == "CORS 是什么"
    assert "跨域资源共享" in session.messages[1]["content"]

    # 第二轮：上一次问答进入 history，强制走 agent 循环
    second = {}

    async def decide2(**kwargs):
        second.update(kwargs)
        return {"action": "finish", "answer": "它指 CORS。[1]"}

    asyncio.run(runner.run_rag_agent(
        "那它呢？", "jwt", decide_fn=decide2,
        session_memory=session, long_term_memory=ltm, user_id="u1",
    ))
    assert len(second["history"]) == 2
    assert second["history"][0]["content"] == "CORS 是什么"
    assert len(session.messages) == 4
# agent-runtime

公共单 Agent 运行时。只通过 `KbqaClient` 访问 kb-qa HTTP API，不依赖 Chroma、SQLAlchemy 或 kb-qa 内部 `app` 包。

业务 Agent 通常直接调用 `run_rag_agent`，由它统一处理 fast path / Agent 循环分流、`history` 与 `context` 注入、工具注册和 verifier 重试：

```python
from agent_runtime import run_rag_agent

result = await run_rag_agent(
    "那它的预检请求是做什么的？",
    token,
    history=[{"role": "user", "content": "CORS 是什么"}],
    context={"agent": "interview_agent", "mode": "qa", "instructions": "..."},
    extra_tools=[],
)
```

`AgentResult` 包含 `answer`、`citations`、`sources`、`trace`、`attempts`、`refused` 与 `route`（`fast` 或 `agent`）。底层仍可单独组合 `AgentRuntime`、`ToolRegistry` 与 `AgentState`。
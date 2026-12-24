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

## 第四章新增模块（Agent 核心机制）

| 模块 | 作用 |
| --- | --- |
| `runtime.py` | 工具循环 + `max_steps` + `no_progress`（连续相同 `(tool,args)` 达 `max_same_action` 次退出）+ `stop_reason` |
| `planning.py` | Plan-and-Execute：`parse_plan` + `run_plan_and_execute`（失败可重规划） |
| `memory.py` | `SessionMemory`（滑窗 + 摘要压缩）、`LongTermMemory`（按 user_id JSON 持久化、敏感信息拒存、按查询召回） |
| `workflow.py` | 状态机 / 槽位填充：`RefundWorkflow`（缺订单槽位先 `list_orders` 让用户选；终态不可回退） |
| `langgraph_flow.py` | LangGraph `StateGraph`：route→retrieve→grade→generate→verify，证据不足循环改写，受 `max_attempts` 限制 |
| `hitl.py` | LangGraph + `SqliteSaver`：退款前 `interrupt()` 暂停，人工 `Command(resume=...)` 后继续，重启可恢复 |
| `mcp_tools.py` | MCP stdio 客户端适配：`open_mcp_session` / `make_mcp_retrieve_tool`，tenant 由可信调用方注入 |
| `scripts/eval_tool_selection.py` | 真实 LLM 工具选择实验：描述工程（brief/before/after）与工具粒度（fine/current/coarse） |

```python
from agent_runtime.memory import LongTermMemory, SessionMemory
from agent_runtime.planning import run_plan_and_execute
from agent_runtime.workflow import RefundWorkflow

session = SessionMemory()
long_term = LongTermMemory("data/long_term_memory.json")
result = await run_rag_agent(
    "那我之前说的目标城市是哪？", token,
    session_memory=session, long_term_memory=long_term, user_id="u1",
)
```
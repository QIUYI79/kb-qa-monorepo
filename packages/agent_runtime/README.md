# agent-runtime

公共单 Agent 运行时。只通过 `KbqaClient` 访问 kb-qa HTTP API，不依赖 Chroma、SQLAlchemy 或 kb-qa 内部 `app` 包。

```python
from agent_runtime import AgentRuntime, AgentState, KbqaClient, ToolRegistry
from agent_runtime.llm import make_decide
from agent_runtime.tools import make_calc_tool, make_refuse_tool, make_retrieve_tool

async def run(question: str, token: str):
    async with KbqaClient(token=token) as kbqa:
        registry = ToolRegistry()
        registry.register(make_retrieve_tool(kbqa))
        registry.register(make_calc_tool())
        registry.register(make_refuse_tool())
        return await AgentRuntime(make_decide(), registry).run(
            AgentState(goal=question, context={"source": "interview-agent"})
        )
```
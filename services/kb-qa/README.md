# kb-qa

> 定位：新架构见仓库根 [README](../../README.md)；本文件只描述 `services/kb-qa` 及旧 `/api/chat` 兼容路径（`app/agent` + MCP）。
> 新业务 Agent `agents/interview_agent` 走 HTTP 调 `/api/v1/retrieve`、`/api/v1/rag/answer`，**不走 MCP**。

企业知识库智能问答系统：文档上传 → 解析 → 分块 → 向量化 → 检索 → 生成，带引用溯源与多租户隔离。

技术栈：Python · FastAPI · Pydantic · Chroma · JWT · pytest · MCP

## 当前能力

（以下 `mode=fast/agent/auto` 与 MCP 均指 `services/kb-qa` 自带的旧 `/api/chat` 兼容路径）

- `mode=fast`：单次 RAG 检索与生成。
- `mode=agent`：真实 LLM 决策循环，支持 `retrieve / calc / refuse` 工具、错误回填、最大步数拒答。
- `mode=auto`：简单问题走 `fast`，复杂/多跳问题走 `agent`。
- Agent 默认通过 MCP stdio 调用知识检索工具；租户由服务端注入，模型只能看到 `question` 参数。
- Agent 答案在线经过 verifier：`accept` 直接返回，`retry` 带反馈重跑一次，最终不合格则安全拒答。

## MCP 服务

```powershell
python -m app.mcp.server
```

也可在 `.env` 中设置 `MCP_ENABLED=0`，让 Agent 使用进程内检索工具。

> 开发中（2026.11 – 至今）

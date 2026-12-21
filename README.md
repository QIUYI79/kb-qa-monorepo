# kb-qa

企业知识库智能问答系统：文档上传 → 解析 → 分块 → 向量化 → 检索 → 生成，带引用溯源与多租户隔离。

技术栈：Python · FastAPI · Pydantic · Chroma · JWT · pytest · MCP

## 当前能力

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

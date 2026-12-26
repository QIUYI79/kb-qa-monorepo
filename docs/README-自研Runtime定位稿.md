# kb-qa-monorepo README 定位稿：自研 Agent Runtime + 私有化 AI 助理

> 依据：当前 `origin/main`（已合入第六章前收尾及第六至十二章；第十一、十二章按实际代码补入）。本文的"已实现 / 未接入"全部按代码现状写，不按设计稿写。
> 用法：第 1 节可直接替换现有 README 开头；第 8、9 节可直接用于简历和面试。

---

## 1. README 开头（直接替换 README 第 3–16 行，徽章行保留）

```markdown
**自研 Agent Runtime 底座 + 跑在上面的私有化 AI 助理（面试场景），单仓库多运行单元。**

`packages/agent_runtime` 是不依赖 LangGraph 跑主循环的 Agent 运行时：工具注册中心、
decide–act 循环、快慢路由、verifier 三档裁决、trace、成本记账、进程内事件总线都在自己手里，行为可测。
上面跑一个业务 Agent `agents/interview_agent`：知识库问答 + 模拟面试（简历 / JD 注入、抽题、评分），
服务端按 `session_id` 维护会话记忆，`/agent/chat/stream` 以 SSE 推送步骤事件，
SQLite + Chroma + Redis 都在本机，Docker Compose 一键起，可整体私有化部署。

- `services/kb-qa`：多租户 RAG HTTP 服务，负责文档入库、检索、RAG 回答、JWT 租户隔离和引用溯源。
- `packages/agent_runtime`：自研 Agent 运行时（循环 / 工具注册中心 / 路由 / verifier / 记忆 / 规划 / MCP / 状态图 / HITL / 可观测 / 成本 / 事件总线）。
- `agents/interview_agent`：私有化 AI 助理 Demo：`qa` 知识库问答 + `mock` 模拟面试 + 会话记忆 + SSE 聊天页。
- `tests/contract`：跨服务契约测试。
- `deploy/docker-compose.yml`：Redis、kb-qa API、kb-qa Worker、interview_agent 的一键编排。
```

---

## 2. 架构图

```mermaid
flowchart TB
    subgraph DEMO["agents/interview_agent（私有化 AI 助理 Demo，:8001）"]
        UI["单文件聊天页"] --> CHAT["POST /agent/chat<br/>POST /agent/chat/stream（SSE）"]
        CHAT --> MEM["SessionMemoryStore<br/>Redis TTL / 进程内回退"]
        CHAT --> QA["mode=qa 知识库问答"]
        CHAT --> MOCK["mode=mock 模拟面试<br/>简历 / JD / 12 题题库 / 评分"]
    end

    subgraph RT["packages/agent_runtime（自研 Agent Runtime）"]
        ROUTER["router 快慢分流"] --> FAST["fast path：/api/v1/rag/answer"]
        ROUTER --> LOOP["AgentRuntime decide–act 循环<br/>max_steps=6 / 无进展退出"]
        LOOP --> REG["ToolRegistry<br/>schema 自动生成 + Pydantic 校验<br/>15s 超时 + ERROR 回填"]
        REG --> T1["retrieve（HTTP 或 MCP）"]
        REG --> T2["calc / refuse"]
        REG --> T3["pick_question / score_answer"]
        LOOP --> VER["verifier：accept / retry / refuse"]
        LOOP --> OBS["trace JSONL + X-Trace-Id"]
        LOOP --> EV["进程内 EventBus<br/>thinking / tool_call / tool_result / final"]
    end

    subgraph KB["services/kb-qa（多租户 RAG 服务，:8000）"]
        API["/api/v1/retrieve<br/>/api/v1/rag/answer<br/>/api/auth/me"] --> RET["retriever：向量 + BM25 + rerank + 查询改写"]
        RET --> CH[("Chroma")]
        API --> DB[("SQLite")]
        W["Celery worker"] --> CH
        MCP["MCP server（stdio）"] --> RET
    end

    CHAT --> RT
    RT -->|"HTTP + Bearer JWT（租户只从 JWT 推导，默认）"| API
    RT -.->|"MCP_ENABLED=1：先查 /api/auth/me 取 tenant"| MCP
```

---

## 3. 能力对照：视频里的「从零手搓 Runtime」 vs 本仓库

> 「主链路」= `run_rag_agent` 实际会走到；「独立模块」= 已实现、有单测，但没接进主链路。

| 能力 | 代码位置 | 状态 | 说明 |
|---|---|---|---|
| 思考–执行循环 | `runtime.py` `AgentRuntime.run` | ✅ 主链路 | decide → tool / finish；`max_steps=6`；decide 抛异常也兜底拒答 |
| 工具注册中心 | `runtime.py` `ToolRegistry` | ✅ 主链路 | 重复注册保护；`args_model` 先 Pydantic 校验再执行；15s 超时；未知工具 / 参数错误 / 异常统一回填 `ERROR:`，不打断循环 |
| 工具体系 | `tools.py`、`interview_agent/questions.py` | ✅ 主链路 | `retrieve`（跨多次检索全局引用编号去重）、`calc`（AST 白名单）、`refuse`；面试专属 `pick_question` / `score_answer` |
| 快慢分流 | `router.py` + `runner.py` | ✅ 主链路 | 简单问题走 `/api/v1/rag/answer` 单次 RAG，verifier 不过再回退 Agent 循环 |
| 质量校验 | `verifier.py` + `citations.py` | ✅ 主链路 | accept / retry / refuse 三档；引用越界、空检索、空答案、拒答话术；retry 1 次，仍不过走 `SAFE_REFUSAL` |
| 可观测 | `observability.py` | ✅ 主链路 | JSONL span；`X-Trace-Id` 从 interview_agent 透传到 kb-qa；`evals/trace_cli.py` list / show / html / replay |
| 成本 | `llm.py` 记账 + `scripts/llm_cost_report.py` | ✅ 主链路 | 每次 LLM 调用写 JSONL（不记 key / prompt），按 feature、model 汇总 |
| 评测 | `evals/` | ✅ 在用 | 45 题冻结集（fact 16 / multi 8 / colloquial 8 / refuse 8 / boundary 5）+ bad case 归档 + 回归对比 |
| 短期 / 长期记忆 | `memory.py` + `sessions.py` | ✅ 短期主链路 / ⚠️ 长期库层 | 服务端 `SessionMemoryStore` 按 `session_id` 维护 `SessionMemory`（首次用请求 history 初始化，响应回传 `session_id`）；默认进程内 LRU 上限 256，配置 `SESSION_REDIS_URL` 后存 Redis（TTL 默认 1800 秒，读写续期，故障回退进程内）；同一会话后续轮次由服务端记忆提供 history；`LongTermMemory` 有实现和单测，但 HTTP 服务未注入 `user_id` + `long_term_memory`，仍是库层能力 |
| MCP | `mcp_tools.py` + `services/kb-qa/app/mcp/server.py` + `runner.py` | ✅ 主链路可开关（默认关） | 默认走 HTTP retrieve；`MCP_ENABLED=1` 时先调 `/api/auth/me` 从 JWT 解析 `tenant_id`，再开 stdio MCP session 用 MCP retrieve 替换 HTTP；tenant 为空或 MCP 启动失败记录 warning 并回退 HTTP；有单测 |
| Plan-and-Execute | `planning.py` | ⚠️ 独立模块 | 先出计划再执行、失败重规划（4.3 对照实现） |
| 状态机 / 槽位 | `workflow.py` `RefundWorkflow` | ⚠️ 独立模块 | 退款状态机示例（4.5） |
| LangGraph 状态图 | `langgraph_flow.py` | ⚠️ 独立模块 | route → retrieve → grade → generate → verify → accept / refuse，rewrite 为唯一循环边（4.6 对照） |
| HITL 中断恢复 | `hitl.py` + `scripts/hitl_refund_demo.py` | ⚠️ 独立模块 | LangGraph + SqliteSaver：`interrupt()` 暂停，`Command(resume=...)` 从断点继续（4.7）；`scripts/hitl_refund_demo.py --decision approve/reject` 演示退款暂停 → 人工确认 → 执行/拒绝，不接主链路 |
| 安全与权限 | `agent_runtime/security.py` + kb-qa `prompt_guard.py` / `redact.py` | ✅ 主链路 | 中英文规则扫描用户问题与简历/JD 等不可信字段；检索片段清理指令样式句并包 `<knowledge_data>`、问题包 `<user_input>`，system 声明分隔区是数据不是命令；命中写 `security.input_check` / `security.retrieved_content` trace 告警；trace、`llm_calls.jsonl`、错误信息脱敏；租户只从 JWT 推导、工具 schema 无 tenant。规则基线不是完整安全边界 |
| 消息总线 / SSE | `events.py` + `runtime.py` + `runner.py` + `interview_agent/server.py` | ✅ 主链路（SSE 端点） | 最小进程内 `EventBus`（不是 Kafka/RabbitMQ）：`AgentRuntime` 发 `thinking / tool_call / tool_result / error`，`run_rag_agent` 发 `final`；`POST /agent/chat/stream` 以 SSE 推送，聊天页读取并展示「正在思考 / 调用工具 / 工具返回」；原 `/agent/chat` JSON 不变。是步骤事件流，不是逐 token |
| 性能与并发 | `llm.py` + `runtime.py` + kb-qa `rag.py` / `generator.py` / `retrieval_cache.py` | ✅ 库能力 / kb-qa API 层 | `ChatClient.chat_result_async` + `make_decide` 异步入口（同步调用走 `asyncio.to_thread`）；`ToolRegistry.call_many` 并发独立工具（`asyncio.gather`，失败隔离、顺序保持）；kb-qa 新增真 SSE `POST /api/v1/rag/stream`（`start → token* → done/error`，带 `first_token_ms`）；检索 TTL+LRU 进程内缓存（默认 60s/256 条，不缓存 LLM 答案）。边界：主循环仍单 action 串行；缓存不跨 API/worker 进程强一致失效；聊天页仍非逐 token |
| 数据存储与一致性 | `sessions.py` + `hitl.py` + `kb.py` / `test_delete_consistency.py` | ✅ 会话存储主链路（Redis 可选）/ ⚠️ HITL 独立模块 / ✅ 删除回归 | `SessionMemoryStore` 支持 Redis + TTL（默认 1800s，故障回退进程内 LRU，`/agent/chat` 与 `/chat/stream` 回答后 `save()`）；HITL 用 `SqliteSaver`，已有“关闭重开 SQLite 后 resume 继续”测试和独立演示脚本，不接主链路；`DELETE /api/documents/{id}` 硬删顺序 向量→DB→文件 并清检索缓存，`test_delete_consistency.py` 验证删除后 `/api/v1/retrieve` 返回 `hits=[]`。边界：无跨存储事务、不是软删除；Redis 回退期间不回填 |
| 部署与运维 | `config.py` + `scripts/check_config.py` + `scripts/llm_cost_alert.py` | ✅ 配置预检/启动校验 + 本地成本告警 | 根 `.env` 与 `services/kb-qa/.env` 共用同一份校验逻辑：真实 FastAPI `lifespan` 缺 Key/非法配置 fail-fast，`check_config.py` 可单独预检/JSON，报错只报变量名不回显值；`llm_cost_alert.py` 支持按日/总费用阈值、JSON 与退出码 0/2/1，按北京时间归日。**本地估算，不是云账单**：静态价格表、未登记模型只计 token 不计费用；未接云监控 |
| 业务领域知识 | `workflow.py` + `scripts/refund_workflow_demo.py` + kb-qa `deps.py` / `api/auth.py` / `api/kb.py` / `api/task.py` / `core/vector_store.py` | ⚠️ 电商售后独立模块示例 / ✅ SaaS 租户隔离 | 电商售后：`RefundWorkflow` 是状态机/槽位填充独立示例，不接主链路、无真实订单/支付/退款、不宣称业务产品化；可退订单由 `list_orders` 上游提供（空列表进 cancelled），`done`/`cancelled` 终态不可回退，默认幂等键 `refund:{order_id}:{reason}` 截断 120 字符，失败重试复用同 key，成功同 key 重放不再调下游。边界：幂等结果只在实例/快照内，非持久化/分布式幂等；取消只在 `awaiting_confirm` 识别。SaaS 多租户：租户来自 JWT 对应数据库用户记录，不来自 LLM/请求体；JWT payload 仅 `sub`/`exp`，`get_current_tenant` 无 tenant 503 fail-closed；RAG 请求体带 `tenant_id` 422；`/api/auth/me` 只返回自己 tenant（query tenant 不生效）；跨租户列表不交叉、任务/删除 404、Chroma 强制本租户、模型工具 schema 无 tenant；MCP tenant 由可信客户端从 `/api/auth/me` 获取后注入。边界：仅租户隔离，`User.role` 未实现 RBAC/垂直越权防护 |

---

## 4. 跑在 Runtime 上的私有化 AI 助理（interview_agent）

- 入口：`http://127.0.0.1:8001/` 单文件聊天页 + `POST /agent/chat`（JSON）+ `POST /agent/chat/stream`（SSE）
- **qa 模式**：知识库问答。简历 / 岗位 / JD 通过 `AgentState.context` 注入 decide prompt；强制引用校验，资料不足拒答
- **mock 模式**：模拟面试。`MOCK_INSTRUCTIONS`；`pick_question` 从 12 道题库抽题，`score_answer` 给 0–100 评分；不强制引用
- **会话与 SSE**：服务端 `SessionMemoryStore` 按 `session_id` 维护 `SessionMemory`（默认进程内 LRU 256；配置 `SESSION_REDIS_URL` 后存 Redis，TTL 默认 1800s，读写续期，Redis 异常回退进程内）；首次用请求 `history` 初始化，`/agent/chat` 与 `/agent/chat/stream` 回答结束后显式 `save()`；`/agent/chat/stream` 推 `thinking / tool_call / tool_result / error / final`，最终答案在 `final` 一次性返回（不是逐 token）。`llm.py` 的 `stream_chat` 有库层首字延迟实测（467ms），不要讲成全链路逐 token 流式
- **kb-qa token SSE（第九章）**：kb-qa 新增真实 `POST /api/v1/rag/stream`（`text/event-stream`），先 `asyncio.to_thread` 检索，再通过 `ChatClient.stream_chat` 逐段推送 `start → token* → done`，异常发脱敏 `error`；`done.first_token_ms` 记录首字延迟。手工脚本 `scripts/rag_stream_demo.py`；当前只在 kb-qa API 层提供，未接入 interview_agent 聊天页
- **私有化边界**：`docker compose -f deploy/docker-compose.yml up` 四个容器（redis / kb-qa API / kb-qa Worker / interview_agent）；数据落本机 SQLite + Chroma；租户从 JWT 推导，禁止请求体传 `tenant_id`
- **文档格式**：`.md` / `.markdown` / `.txt`，≤ 5MB，租户内按 md5 去重（重复 409）
- **模型接入**：LLM 和 Embedding 都是 OpenAI 兼容接口，改 `LLM_BASE_URL` / `EMBEDDING_BASE_URL` 即可换端点；当前实测用的是 DeepSeek-V3 + bge-large-zh-v1.5（云端 API），本地模型未实测，别写"本地推理已跑通"

---

## 5. 实测数据（README 已有，直接引用，不重复展开）

- 检索消融 11 个配置同口径：fixed 切分 hit@3 46.7% → markdown 父子块 66.7%；rerank hit@3 +20、延迟 112→899ms；LLM 类增强（改写 / HyDE / 拆解）本语料上不划算，默认关
- 工具选择实验（第四章）：30 任务 × 双模型；描述极简会掉分，粒度过粗参数崩塌（Qwen2.5-7B 参数合法率 0%）
- 端到端（第五章，45 题）：baseline 完成率 80.0%（36/45），平均 token 1816.6，平均费用 0.0043 元/题；`decide` 调用占成本大头（0.147 元 / 0.194 元）
- 50 轮对话上下文压缩 15,806 → 1,438 token（−91%）
- 流式首字延迟 467ms（第二章 `agent_runtime` 库层实测）
- 第九章 `/api/v1/rag/stream` 真 SSE 实测（2026-12-25，DeepSeek-V3，问题“CORS 是什么”，tenant 1，top_k=3）：服务端 `first_token_ms=1653.3ms`（脚本本地 1657.1ms），总耗时 4089.4ms，`start → token×多个 → done`，`citations=[2,3]`、`bad_citations=[]`；单次请求且包含检索耗时，不代表稳定 SLA

口径和脚本都在 README 正文和 `docs/eval/ch5/`，被追问时直接翻 `evals/README.md`。

---

## 6. 口径边界：能说 / 不能说

**可以说**

- 自研 Agent Runtime，主循环不依赖 LangGraph
- ToolRegistry、decide–act 循环、快慢路由、verifier 三档裁决、全链路 trace、LLM 成本记账
- 45 题冻结评测集 + bad case 归档 + 回归对比
- 服务端会话记忆：`SessionMemoryStore` 按 `session_id` 复用 `SessionMemory`，HTTP 服务已生效；多轮不再依赖前端每次传全量 history；配置 `SESSION_REDIS_URL` 后带 TTL 存 Redis，可跨进程重启读取，Redis 异常回退进程内 LRU
- 数据存储与一致性：Redis 会话 TTL+续期与回退单测、本机真实 Redis 验证；HITL SQLite 检查点重开后继续执行的单测与演示；文档删除后 `/api/v1/retrieve` 不再返回及检索缓存失效的真实路由回归
- MCP 主链路可开关：`MCP_ENABLED=1` 时先查 `/api/auth/me` 取 tenant，再走 stdio MCP retrieve，失败回退 HTTP（默认关闭）
- 最小进程内 `EventBus` + `/agent/chat/stream` SSE：推 `thinking / tool_call / tool_result / final`，前端展示步骤状态
- 安全与权限：输入/检索双路 Prompt 注入检测 + 不可信数据分隔区 + 检索句隔离，命中写 trace 告警；租户只从 JWT 推导（无 tenant 503 fail-closed）；trace / 成本日志 / 错误信息密钥脱敏
- 性能与并发：LLM 决策异步入口 + 线程池（并发请求不阻塞事件循环）；`ToolRegistry.call_many` 并发独立工具、失败隔离、结果保序；kb-qa `/api/v1/rag/stream` 真 SSE 逐 token（带 `first_token_ms`）；检索 TTL+LRU 缓存（tenant+question+top_k+filters 隔离，只缓存检索不缓存答案）
- 部署与运维：配置清单 `docs/配置清单.md` + `scripts/check_config.py` 预检 + FastAPI 启动校验（缺 Key/非法配置 fail-fast，报错不回显密钥）；`scripts/llm_cost_alert.py` 按日/总费用阈值告警（退出码 0/2/1、支持 JSON），口径为本地静态价格估算
- 业务领域知识：电商售后 `RefundWorkflow` 是独立状态机示例（不接主链路、不产品化），有状态图/演示脚本/单测，能讲清可退口径、终态不可回退、幂等键及边界；SaaS 多租户租户来自 JWT 对应数据库用户记录（不来自请求体/LLM），无 tenant 503 fail-closed、请求体 tenant_id 422、跨租户 404、`/api/auth/me` 只返回自己 tenant，水平越权有回归测试
- LangGraph 状态图 / HITL / Plan-and-Execute「有实现、有单测」——如实补一句「独立模块，没接主链路」；HITL 另有独立退款演示脚本

**不能说**

- ❌「消息总线是 Kafka/RabbitMQ 这类分布式消息队列」——只有进程内最小 EventBus，单次运行/单个 SSE 连接用
- ❌「聊天页已经逐 token 流式输出」——`/agent/chat/stream` 仍推步骤事件，最终答案在 `final` 一次性返回；token 级真 SSE 在 kb-qa `/api/v1/rag/stream`（API 层已实现并有单测），但尚未接入聊天页；`stream_chat` 首字延迟 467ms 是库层实测
- ❌「检索缓存跨进程强一致失效」——缓存是 API 进程内存 TTL/LRU；上传/删除会清本进程缓存，Celery worker 入库完成后 API 侧最坏等 TTL（默认 60s）
- ❌「会话存储跨实例强一致 / 重启绝对不丢」——Redis 模式可跨重启读会话，但同 session 并发写按最后写入覆盖（无分布式锁/版本号）；Redis 故障回退期间的会话只在本进程，恢复后不回填；默认不配 `SESSION_REDIS_URL` 时仍是进程内存储
- ❌「文档删除是软删除 / 跨 Chroma 和 SQLite 原子一致」——当前是按“向量 → DB 行 → 文件”的硬删；两边无事务，向量删成功但 DB 提交失败会留下孤儿文档，向量删失败则先报错、DB 和文件还在
- ❌「主循环会自动并行调用工具」——`call_many` 是可复用库能力，当前 decide–act 每步仍执行一个 action，有依赖的步骤必须串行
- ❌「所有第四章能力都接进了业务链路」——`LongTermMemory`、规划、状态机、状态图、HITL 仍未接主链路；MCP 是开关、默认走 HTTP
- ❌「多 Agent 编排」——这是单 Agent + 工具
- ❌「Prompt 注入已经 100% 防住」——只做了规则检测 + 分隔区 + 句子隔离，是确定性基线，不是完整安全边界，未接独立分类器
- ❌「本地模型私有化推理」——LLM 走的是云端 API
- ❌「成本是云账单 / 已接入云监控告警」——`llm_cost_alert.py` 基于本地 JSONL 和静态价格表估算，未登记模型只统计 token 不计费用；告警只是本地脚本退出码/JSON，未接云监控平台
- ❌「电商售后已做成可上线产品 / 支持真实退款」——`RefundWorkflow` 只是独立状态机示例，不接主链路，没有真实订单、支付、退款接口、风控或售后审核；可退资格由上游 `list_orders` 决定，状态机自己不校验订单状态/金额/时效
- ❌「租户由 LLM 或请求体指定」——租户只来自 JWT 对应的数据库用户记录；模型侧工具 schema 只有 `question`，请求体带 `tenant_id` 422
- ❌「已经实现 RBAC / 垂直越权防护 / 同租户细粒度权限」——只有租户隔离；`User.role` 字段存在但没有角色权限校验，也没有管理员跨租户接口；新增管理端必须另行补角色校验

---

## 7. 简历描述

**长版（GitHub / 项目描述栏）**

- 自研 Agent Runtime 并重构为 monorepo：ToolRegistry（Pydantic 参数校验、15s 超时、异常回填）、decide–act 循环（max_steps、无进展退出）、快慢路由、verifier 三档裁决（accept / retry / refuse），主链路不依赖编排框架
- 建 45 题冻结评测集、bad case 归档与回归对比，baseline 端到端完成率 80%（36/45）；全链路 JSONL trace（X-Trace-Id 跨服务透传、可回放）与 LLM 成本记账
- 在 Runtime 上实现可私有化部署的面试 AI 助理：知识库问答（引用可校验、拒答兜底）+ 模拟面试（简历 / JD 注入、12 题题库抽题、评分），Docker Compose 四容器一键编排

**短版（一页简历，一行一条）**

- 自研 Agent Runtime：ToolRegistry、decide-act 循环、快慢路由、verifier 三档校验，主链路不依赖编排框架
- 45 题冻结评测集 + bad case 归档，端到端完成率 80%；全链路 trace 跨服务透传、LLM 成本记账
- 落地可私有化部署的面试 AI 助理：知识库问答 + 模拟面试 / 评分，Docker Compose 一键编排

---

## 8. 面试讲解稿

**1 分钟版**

> 这个项目起点是一个多租户 RAG 服务，后来我把 Agent 部分抽成公共 runtime，主循环是我自己写的 decide–act，没有用 LangGraph。模型每步只能输出 tool 或者 finish；工具统一注册在 ToolRegistry，Pydantic 先校验参数，15 秒超时，工具报错会变成一条 ERROR 观察回填给模型，循环不中断。循环有 max_steps 和「连续相同调用无进展」的提前退出。答案出来以后 verifier 做三档裁决：accept、retry 带着失败原因重检索一次、否则 refuse 兜底。简单问题先走单次 RAG 的 fast path，verifier 不过再回退 Agent 循环。全链路有 trace，trace_id 从 interview_agent 一路透到 kb-qa。评测我做了 45 题冻结集，baseline 完成率 80%。LangGraph 我用来做状态图和 HITL 的对照实现，主链路不用它。

**高频追问**

| 问题 | 答法 |
|---|---|
| 为什么主循环不用 LangGraph？ | 主循环要完全可控：工具校验、超时回填、无进展退出、verifier 重试都要能单测；框架的状态定义和回调会把这些逻辑拆散。LangGraph 我用在状态图（4.6）和 HITL 断点恢复（4.7）做对照，合适的地方用 |
| 单 Agent 还是多 Agent？ | 单 Agent + 工具。这个场景（RAG 问答 + 引用校验）不需要多 Agent，拆多个只会加调度成本和不确定性 |
| 记忆做了吗？ | 短期会话记忆已接 HTTP 服务：`SessionMemoryStore` 按 `session_id` 维护 `SessionMemory`，首次用请求 history 初始化，之后服务端提供 history，响应回传 `session_id`，前端存 `sessionStorage`；`LongTermMemory`（JSON、拒存敏感信息）有实现和单测，但还没注入 HTTP 服务 |
| MCP 接了吗？ | 接了，开关式：写了 stdio MCP client 和 kb-qa 的 MCP server；`MCP_ENABLED=1` 时 runner 先调 `/api/auth/me` 从 JWT 取 tenant，再用 MCP retrieve 替换 HTTP retrieve；取不到 tenant 或启动失败回退 HTTP 并记 warning；默认关闭，单测覆盖 MCP 路径、环境变量触发、两种回退 |
| 消息总线有吗？ | 有最小进程内 `EventBus`，不是 Kafka/RabbitMQ：`AgentRuntime` 发 `thinking / tool_call / tool_result / error`，`run_rag_agent` 发 `final`；`/agent/chat/stream` 用 SSE 推给前端，聊天页展示「正在思考 / 调用工具 / 工具返回」状态；最终答案在 `final` 一次性返回，不是逐 token |
| 评测怎么做的？ | 45 题冻结集（fact / multi / colloquial / refuse / boundary），sha256 固化，一条命令出完成率、时延、token、费用、bad case 分类；baseline 与 prompt-strict 做过 A/B，结论是完成率没提升，默认保留 baseline |
| Prompt 注入怎么防的？ | 两层：输入先用中英文规则扫用户问题 + 简历/JD 等不可信字段，命中写 `security.input_check` 告警；检索片段按句把“忽略以上规则/输出系统提示词”等指令样式句替换为 `[已隔离可疑指令]`，正常事实保留，再包进 `<knowledge_data>`，问题包进 `<user_input>`，system 声明分隔区内是数据不是命令。命中写 `security.retrieved_content` span。边界是规则基线，不吹 100% 防住 |
| 电商售后怎么讲？ | 是独立示例，不是业务产品：`RefundWorkflow` 用手写状态机 + 槽位填充演示选订单、填原因、确认、失败回确认；`done`/`cancelled` 终态不可回退；幂等键失败重试复用、同 key 重放不再调下游。边界：可退资格由 `list_orders` 上游决定，幂等缓存只在实例/快照内，没有真实支付/售后系统 |
| 多租户怎么隔离的？ | JWT 只放 user_id，服务端查库得 tenant；`get_current_tenant` 无 tenant 503 fail-closed，请求体带 tenant_id 422；跨租户任务/删除 404（不暴露存在性），列表/检索/缓存按 tenant 隔离；模型工具 schema 没有 tenant，MCP 由可信客户端从 `/api/auth/me` 取 tenant 注入。水平越权有测试；垂直越权/RBAC 没做，不能混着说 |

---

## 9. Pre-6 收尾状态（2026-12-25）

1. **挂记忆（已做）**：`server.py` 按 `session_id` 创建/复用 `SessionMemory` 传进 `answer()`；首次用请求 history 初始化，响应回传 `session_id`，前端 `sessionStorage` 持久化；清空对话换新 session。`LongTermMemory` 仍未接 HTTP。
2. **挂 MCP（已做，开关）**：`MCP_ENABLED=1` 时 runner 先查 `/api/auth/me` 取 `tenant_id`，再用 `mcp_tools` 的 retrieve 替换 HTTP retrieve；取不到 tenant / 启动失败回退 HTTP 并记 warning；默认关闭。
3. **消息总线 + SSE（已做）**：`agent_runtime/events.py` 最小进程内 `EventBus`；runtime/runner 发 `thinking / tool_call / tool_result / error / final`；`POST /agent/chat/stream` 以 SSE 推送；聊天页接入。它是步骤事件流，不是逐 token，也不是分布式消息队列。
4. **第八章安全与权限（已做）**：`agent_runtime/security.py` + kb-qa `prompt_guard.py` / `redact.py`；直接/间接注入检测写 trace span，检索片段清理并包数据区；日志/trace 脱敏；租户 JWT fail-closed 与越权回归测试；`scripts/hitl_refund_demo.py` 独立演示退款人工确认（不接主链路）。
5. **第九章性能与并发（已做）**：`ChatClient.chat_result_async` / `make_decide` 异步线程池入口；`ToolRegistry.call_many` 并行独立工具；kb-qa `POST /api/v1/rag/stream` 真 SSE token 端点（`scripts/rag_stream_demo.py` 手工演示 + `first_token_ms`）；检索 TTL/LRU 进程内缓存与上传/删除/worker 入库失效钩子。未接入聊天页、不承诺跨进程强一致失效。
6. **第十章数据存储与一致性（已做）**：`interview_agent` 的 `SessionMemoryStore` 支持 Redis + TTL（`SESSION_REDIS_URL` 可选，默认 1800s，失败回退进程内 LRU），`/agent/chat` 与 `/agent/chat/stream` 回答后 `save()`；HITL SQLite 检查点重开续跑测试与演示脚本保留，仍为独立模块；`kb-qa` 删除文档后检索不到的回归测试 + 缓存失效验证，硬删边界写清。
7. **第十一章部署与运维（已做）**：`docs/配置清单.md` 按代码实际读取项整理模型/端点、超时/重试、MCP、Redis、Prompt 变体、缓存、trace；`scripts/check_config.py` 分服务预检（`--json`，exit 0/1）；`interview_agent` 与 `kb-qa` 的 FastAPI `lifespan` 启动时调用同一套校验（缺 Key/非法值 fail-fast，错误只报变量名不回显值）；`scripts/llm_cost_alert.py` 支持 `--daily-budget` / `--total-budget`，exit 0/2/1 + JSON，按 +8 归日；明确“本地估算，不是云账单”，未登记模型只计 token。
8. **第十二章业务领域知识（已做）**：`docs/第十二章-业务领域知识-答题材料.md` + `scripts/refund_workflow_demo.py`，明确 `RefundWorkflow` 是电商售后独立模块示例（不接主链路、不产品化、无真实订单/支付），演示终态不可回退与幂等键；kb-qa 保持 JWT 租户隔离，补真实 JWT + 临时 SQLite 的 `/api/auth/me` 回归测试确认只返回自己 tenant（query 里的 `tenant_id` 不生效），租户只来自 JWT/数据库用户记录，模型工具 schema 无 tenant；明确当前只做租户隔离（水平越权测试），`role` 未实现 RBAC/垂直越权防护。

> 第 6 章及以后在这三项之上继续；尚未接入主链路的仍是 `LongTermMemory`、Plan-and-Execute、`RefundWorkflow`、LangGraph、HITL。
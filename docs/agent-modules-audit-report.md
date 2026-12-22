# KBQA Monorepo 三模块完整性审计报告

- 审计日期：2026-12-21
- 审计对象：`D:\kb-qa-monorepo`
- 基线提交：`6ed94d0`（审计开始时 `main` 与 `origin/main` 同步，工作区干净）
- 审计范围：`services/kb-qa` 仅核对其对外 v1 API 与测试结果；重点检查 `packages/agent_runtime`、`agents/interview_agent`、`tests/contract`
- 说明：本次只做检查和报告，没有修改业务代码。

---

## 1. 一句话结论

**整个 monorepo 的“最小可运行闭环”是完整的：`interview_agent → agent_runtime → kb-qa v1 HTTP API` 能跑通，测试也通过。**

但如果“完整”指的是“原项目能力全部迁移完”或“面试 Agent 产品功能完整”，**答案是否定的**：

| 模块 | 结论 | 准确说法 |
| --- | --- | --- |
| `services/kb-qa` | 按你的确认视为已完成 | 本次只验证了 v1 RAG HTTP 边界和测试，没有重新审计全部 RAG 内部实现 |
| `packages/agent_runtime` | **MVP 单 Agent RAG 运行时完整可用；平台化能力未完全接完** | 核心循环、工具、HTTP 边界、verifier、runner 都能用；但 `context`、`router`、MCP 迁移等存在缺口 |
| `agents/interview_agent` | **最小样例 Agent 完整可运行；面试业务功能不完整** | 目前是 19 行的薄封装 + CLI，只能单轮问答，不是完整的面试 Agent |
| `tests/contract` | 完整通过 | 5 个跨服务契约测试在真实 uvicorn 上通过 |

---

## 2. 本次实际验证结果

| 验证项 | 命令/方式 | 结果 |
| --- | --- | --- |
| Agent Runtime + Interview Agent 单测 | `pytest packages/agent_runtime/tests agents/interview_agent/tests -o addopts="" -q` | **18 passed**（`agent_runtime` 17 + `interview_agent` 1） |
| kb-qa 非 E2E 单测 | `pytest -m "not e2e" -o addopts="" -q`（在 `services/kb-qa`） | **79 passed, 19 deselected** |
| 跨服务契约测试 | 启动真实 uvicorn 后执行 `pytest tests/contract` | **5 passed** |
| 源码编译 | `python -m compileall -q packages/agent_runtime/src agents/interview_agent/src` | 通过 |
| 真实 Agent 冒烟 | `interview_agent.answer("CORS 和 CSRF 有什么区别？", token)` | 通过：`citations=[1,4]`、`bad_citations=[]`、`sources=5`、`attempts=1`、`refused=false`、`steps=3` |
| 覆盖率/静态检查 | `coverage`、`ruff` | 当前 `.venv` 未安装，未获得行覆盖率与 lint 结果 |

> 测试服务已在检查后停止，端口 8000 当前空闲；临时日志和探针文件已清理；除本报告文件外，仓库工作区保持干净。

---

## 3. `packages/agent_runtime` 审计

### 3.1 已确认完成的能力

| 能力 | 文件 | 状态 | 说明 |
| --- | --- | --- | --- |
| 工具抽象与注册中心 | `runtime.py` | 完整 | `Tool`、`ToolRegistry`、重复注册保护、schema 文本拼接 |
| 工具调用容错 | `runtime.py` | 完整 | 未知工具、超时、异常均回填为 `ERROR: ...` 观察结果，不直接打断循环；observation 截断到 4000 字符 |
| Agent 决策循环 | `runtime.py` | 完整 | `decide → tool/finish` 循环、`max_steps` 上限、未知 action 错误回填、步数耗尽拒答、trace 记录 |
| HTTP 知识边界 | `kbqa_client.py` | 完整 | 只走 `/api/v1/retrieve` 与 `/api/v1/rag/answer`；Bearer JWT；请求体不暴露 `tenant_id`；`question`/`top_k` 参数校验；非 200 抛错 |
| 转义引用编号 | `tools.py` | 完整 | `retrieve` 工具维护跨多次检索的全局引用池，按 `chunk_id` 去重并返回全局编号 `n` |
| 计算工具 | `tools.py` | 完整 | `calc` 走 AST 白名单，只支持数字与 `+ - * / ( )`，禁用 `eval` |
| 拒答工具 | `tools.py` | 完整 | `refuse` 返回 `{"refused": True, "reason": ...}` |
| LLM JSON 决策 | `llm.py` | 基本完整 | OpenAI 兼容 `ChatClient`；严格 JSON 解析；失败重试 2 次；最终兜底 `finish` 拒答 |
| Verifier 三档裁决 | `verifier.py` | 完整 | `accept / retry / refuse`；空答案、空检索、越界引用、无引用、拒答话术均有规则 |
| 高层 Runner | `runner.py` | 基本完整 | 组装 `retrieve/calc/refuse` 工具、调用 `AgentRuntime`、提取引用、调用 verifier、失败重试 1 次、返回 `AgentResult` |
| 包边界 | 源码全局 | 完整 | 未发现 `from app`、`import app`、`chromadb`、`sqlalchemy` 依赖；依赖仅 `httpx`、`python-dotenv` |

**结论：作为“单 Agent RAG 运行时 MVP”，这一层是完整且能工作的。**

### 3.2 关键缺口（按优先级）

#### P1：`AgentState.context` 是死字段，业务上下文没有进入决策

证据：
- `runtime.py:59` 定义了 `AgentState.context`；
- `runner.py:60` 把业务 Agent 传入的 `context` 放进 `AgentState`；
- 但 `runtime.py:77-81` 调用 `self._decide(goal=..., tools=..., trace=...)`，没有传 `context`；
- `llm.py:98-102` 的 `_decide` 签名也只有 `goal / tools / trace`，prompt 中没有业务上下文。

实测探针：
```text
decide_kwargs= ['goal', 'tools', 'trace']
context_received= False
```

影响：
- `interview_agent` 里写的 `context={"agent": "interview_agent", "domain": "interview-preparation"}` **完全不起作用**；
- 根 `README.md` 写的“业务 Agent 只写业务上下文”、`docs/architecture.html` 写的“只修改业务上下文”目前**与实现不一致**；
- 后续新建业务 Agent 时，无法通过 `run_rag_agent(context=...)` 注入角色、领域、回答风格或业务规则。

#### P1：`router.py` 已写好但没有接入主链路

证据：
- `packages/agent_runtime/src/agent_runtime/router.py` 定义了 `is_simple(question)`；
- 在新包源码中没有任何模块 import 它，`runner.py` 也没有使用；
- 新包测试中没有 `test_router.py`。

影响：
- 新 Agent 路径没有“简单问题直达 fast path / 复杂问题才走 Agent 循环”的降级策略；
- 旧 `/api/chat` 的 `mode=auto` 有 `is_simple` 分流（`services/kb-qa/app/api/chat.py:177`），新 `interview_agent` 路径没有对应能力；
- 简单问题仍会走完整 `decide → retrieve → decide → finish`，至少 2 次 LLM 决策调用，延迟和成本更高；
- `KbqaClient.rag_answer()` 虽然实现了并有单测，但 `runner.py` / `interview_agent` 从未调用它。

#### P1：MCP 能力没有迁移到新 `agent_runtime`

证据：
- 旧路径 `services/kb-qa/app/agent/mcp_client.py` + `services/kb-qa/app/mcp/server.py` 提供 MCP stdio 检索，旧 `/api/chat` 通过 `MCP_ENABLED` 使用；
- 新 `packages/agent_runtime` 只有 `KbqaClient` HTTP 检索，没有 MCP client、MCP tool、MCP 配置项或相关测试。

影响：
- 如果新架构的目标是“HTTP only”，那么这是合理取舍，但应在文档中明确写明“MCP 仅保留在旧兼容路径”；
- 如果简历/面试中要讲“新 Agent Runtime 使用 MCP 工具”，当前代码不支持这个说法；
- 旧 `app/agent` 仍保留完整实现，与新 `agent_runtime` 存在两套 runtime/tools/verifier/router/llm，长期有行为漂移风险。

#### P2：`refuse` 工具没有成为运行时级终止动作

- `make_refuse_tool` 返回 `{"refused": true}` 只是普通 observation；
- `AgentRuntime` 不会因为模型调用 `refuse` 就直接结束，仍需模型再输出 `finish`；
- 如果模型调用 `refuse` 后没有继续正确决策，会多消耗步数，极端情况下落入 `max_steps` 兜底拒答。

#### P2：`run_rag_agent` 没有业务自定义工具入口

- 目前 `runner.py` 固定注册 `retrieve`、`calc`、`refuse`；
- 业务 Agent 如果需要额外工具，只能绕过 `run_rag_agent`，自己使用 `AgentRuntime + ToolRegistry` 重新组装；
- 对当前 `interview_agent` 够用，但作为“公共运行时”扩展性还不完整。

#### P2：健壮性与可移植性待补

- `KbqaClient` 没有网络重试、401/403/404 分类异常、token 过期处理；
- `ChatClient` 没有关闭方法，长期进程存在连接资源管理问题；
- `AgentRuntime` 默认 `decide` 不会抛异常（`make_decide` 内部兜底），但自定义 `decide` 抛异常会直接中断整次运行；
- `config.py` 通过 `Path(__file__).resolve().parents[4] / ".env"` 定位仓库根，仅在当前 monorepo/editable 安装布局下可靠；打成 wheel 安装到 site-packages 后会退回当前工作目录查找 `.env`。

### 3.3 测试覆盖缺口

现有 17 个 `agent_runtime` 测试覆盖了主路径，但没有覆盖以下关键分支：

- `llm.py`：`_parse` 容错、JSON 模式、重试后兜底拒答；
- `router.py`：`is_simple` 分类（因为模块本身没接入）；
- 多次 `retrieve` 调用的全局引用编号去重（`merge_numbered_hits` 只有单次调用测试）；
- `ToolRegistry.call` 的未知工具、超时、工具异常、参数类型错误；
- `KbqaClient` 的 `question` 为空、`top_k` 越界、401/404 响应；
- `verifier.py` 的越界引用、拒答话术归一化、`strict_rag=False`；
- `runner.py` 的“第一次 retry、第二次 accept”、无命中直接拒答、`max_steps` 耗尽；
- `AgentState.context` 传递（目前没有这个功能，所以也没有测试）。

---

## 4. `agents/interview_agent` 审计

### 4.1 已确认完成的能力

| 能力 | 文件 | 状态 | 说明 |
| --- | --- | --- | --- |
| 业务入口函数 | `agent.py` | 完整（薄封装） | `answer(question, token, base_url, top_k)` 调用 `run_rag_agent` |
| 命令行入口 | `cli.py` | 完整 | `python -m interview_agent "问题"`，支持 `--token`、`--base-url`、`--top-k`，输出 JSON |
| 打包入口 | `pyproject.toml` | 完整 | 提供 `interview-agent = interview_agent.cli:main` |
| 配置读取 | `config.py` | 完整 | 仅转导出 `agent_runtime.config.get_env` |
| 边界隔离 | 源码 | 完整 | 不直接访问 Chroma、SQLAlchemy、kb-qa `app` 包 |
| 单测 | `tests/test_agent.py` | 基础 | 1 个 mocked 测试，验证委托给 `run_rag_agent` |
| 真实冒烟 | 本次实测 | 通过 | 返回 `[1,4]` 合法引用、5 个来源、1 次尝试、未拒答 |

**结论：作为 monorepo 的第一个“可运行样例 Agent”，它是完整的。**

### 4.2 作为“面试 Agent”还不完整

`agents/interview_agent/src/interview_agent/agent.py` 总共 19 行，实际只做一件事：把问题、JWT 和 `context` 转给公共 `run_rag_agent`。当前不具备：

- **没有真正生效的面试领域上下文**：传入的 `context` 在 runtime 中未被读取，也没有面试专用 system prompt；
- **没有多轮对话**：CLI 一次只接受一个问题，进程结束即丢失上下文，没有 session/memory；
- **没有简历/JD 处理**：不能上传简历、解析岗位 JD、按岗位要求出题；
- **没有模拟面试流程**：没有追问、逐题评分、STAR 结构评估、反馈报告；
- **没有面试专用工具**：只有公共的 `retrieve`、`calc`、`refuse`；
- **没有面试领域知识数据**：当前 `services/kb-qa/data/files` 里是 git/http/docker/fastapi/python/redis 等技术文档，没有面试题库或岗位知识；
- **没有 Agent 独立 HTTP 服务或部署文件**：只能在本地用 CLI 调用；`deploy/docker-compose.yml` 只编排 kb-qa API/Worker/Redis，不包含 `interview_agent`；
- **测试只有 1 个 mock 单测**：没有 CLI 启动测试、输出 JSON 测试、真实跨服务 CLI 测试。

准确描述应是：**“基于 agent_runtime 的第一个业务 Agent 示例 / 面试知识库问答 CLI”**，不是完整的面试 Agent 产品。

---

## 5. 跨服务与文档一致性

### 5.1 已验证通过的边界

- `POST /api/v1/retrieve`：返回 `hits[{chunk_id,text,score,meta}]`；
- `POST /api/v1/rag/answer`：返回 `answer/citations/bad_citations/sources`；
- 请求体带 `tenant_id` 返回 422，租户只从 JWT 推导；
- 未带 JWT 调用 v1 接口返回 401；
- OpenAPI 中确实声明两个 v1 路由及请求 schema；
- 上述 5 项均被 `tests/contract/test_rag_v1_contract.py` 覆盖并通过。

### 5.2 文档与实现不一致处

1. `README.md:7` 和 `docs/architecture.html:111` 说“业务 Agent 只写业务上下文”，但 `context` 当前不会进入 Agent 决策 prompt；
2. `README.md:6` 说 `agent_runtime` 负责“规划、工具调度、循环、Prompt、verifier 和 KbqaClient”，其中“规划”目前只有固定 JSON decide 循环，没有多步规划器，也没有接入 `router`；
3. `docs/architecture.html` 把 `/api/v1/rag/answer` 与 `/api/v1/retrieve` 都画在公共运行时调用路径上，但当前 `runner` 只走 `retrieve`；`rag_answer` 只是客户端方法，未被业务 Agent 使用；
4. 旧 `services/kb-qa/app/agent` 仍在仓库中，和新 `agent_runtime` 存在功能重叠，文档没有标记旧实现为 `DEPRECATED` 或限定其兼容范围。

---

## 6. 完整性评级

按“当前要交付一个能跑、能讲清楚边界的 monorepo 项目”的标准：

| 维度 | 评级 | 依据 |
| --- | --- | --- |
| 仓库拆分与包安装 | 完整 | 根 `requirements.txt` 可安装两个 editable 包，目录边界清晰 |
| kb-qa v1 API 边界 | 完整 | 5 个真实契约测试通过；JWT 租户隔离有效 |
| Agent Runtime 核心闭环 | 完整 | ToolRegistry、循环、超时回填、retrieve、verifier retry、runner、拒答均有实现和测试 |
| Agent Runtime 平台扩展能力 | 部分完整 | `context` 未注入、`router` 未接入、`rag_answer` 未使用、MCP 未迁移、自定义工具入口缺失 |
| Interview Agent 可运行性 | 完整（最小样例） | CLI 和真实冒烟通过 |
| Interview Agent 面试业务功能 | 未完成 | 仅单轮 RAG 薄封装，没有面试流程、多轮、简历/JD、评分等 |
| 测试完整度 | 基础完整、边界不足 | 18 + 79 + 5 全部通过，但边界用例缺少，且环境没有 coverage 工具 |
| 部署完整度 | 部分完整 | kb-qa 有 Docker Compose；两个 Agent 包没有容器/服务编排 |

---

## 7. 建议的下一步（按优先级）

### P0：在对外称“完整”之前先处理

1. **打通业务上下文**：让 `AgentRuntime` 把 `context` 传给 `decide`，并在 `make_decide` 的 prompt 中渲染（至少支持 domain/persona/system instruction），同时补测试。
2. **明确 `interview_agent` 的定位**：
   - 如果目标是“面试 Agent 产品”，需要补多轮会话、简历/JD、题库/追问/评分等真实业务功能；
   - 如果只是第一个示例，建议在 README/简历里如实写成“业务 Agent 示例 / RAG 问答 Agent”，不要写成完整面试系统。

### P1：补平台能力或删掉误导性的死代码

3. 接入 `router.is_simple`，让简单问题走 fast path（可复用 `KbqaClient.rag_answer`）；或者若确定不做快慢分流，就移除 `router.py` 并在文档说明。
4. 明确 MCP 去向：要么把 MCP retrieve 适配器迁入 `agent_runtime` 并测试，要么在 README 标明“MCP 仅属于旧 `/api/chat` 兼容路径”；简历若要写 MCP，需要有新路径证据。
5. 给 `run_rag_agent` 增加 `extra_tools` 或自定义工具注册钩子，避免业务 Agent 只能回退底层 `AgentRuntime`。

### P2：健壮性与测试

6. 补 `llm.py`、`router.py`、`citations.py` 的单元测试；补多轮 retrieve 引用去重、工具超时、401/404、verifier 边界、runner retry-then-accept 等测试。
7. 给 `KbqaClient` 增加网络异常/超时/鉴权错误分类与有限重试；给 `ChatClient` 增加关闭接口；为 `AgentRuntime` 增加 decide 异常兜底。
8. 评估 `config.py` 的根 `.env` 定位方式，避免非 editable 安装时找不到配置。
9. 后续把旧 `services/kb-qa/app/agent` 标记 `DEPRECATED`，再决定是否单独提交清理，避免双份 runtime 漂移。

---

## 8. 简历/面试可用的准确表述

**可以写：**
- 将单体 RAG 项目重构为 monorepo，保留 Git 历史并将原服务迁入 `services/kb-qa`；
- 抽离独立 `agent_runtime`：自定义 `ToolRegistry`、`decide-act` 循环、工具超时错误回填、trace、`max_steps` 拒答、JSON 决策重试、`accept/retry/refuse` verifier；
- 通过版本化 `/api/v1` HTTP API 和 `KbqaClient` 解耦业务 Agent 与 RAG 服务，保留 JWT 租户边界与引用校验；
- 建立 `interview_agent` 示例 Agent、跨服务契约测试和真实链路冒烟。

**当前不建议写：**
- “完整多轮面试 Agent”——目前只有单轮薄封装；
- “新 Agent Runtime 使用 MCP”——新运行时尚未迁移 MCP；
- “业务上下文注入 Prompt 生效”——`context` 目前是死字段；
- “完整 Agent 平台/自动路由”——`router` 尚未接入主链路。

---

## 9. 关键证据索引

- `packages/agent_runtime/src/agent_runtime/runtime.py:59,77-81`：`context` 定义与 decide 调用参数
- `packages/agent_runtime/src/agent_runtime/runner.py:34-108`：runner 主流程与 verifier retry
- `packages/agent_runtime/src/agent_runtime/router.py:8-17`：未接入的 `is_simple`
- `packages/agent_runtime/src/agent_runtime/kbqa_client.py:42-60`：v1 HTTP 客户端与 `rag_answer`
- `packages/agent_runtime/src/agent_runtime/tools.py:35-50,53-81`：引用池与 retrieve 工具
- `packages/agent_runtime/src/agent_runtime/llm.py:87-120`：JSON decide 与兜底拒答
- `packages/agent_runtime/src/agent_runtime/verifier.py:69-92`：三档裁决
- `agents/interview_agent/src/interview_agent/agent.py:9-22`：19 行业务封装
- `agents/interview_agent/src/interview_agent/cli.py:11-34`：单轮 CLI
- `services/kb-qa/app/api/rag.py:30-96`：v1 retrieve / rag/answer
- `services/kb-qa/app/agent/mcp_client.py:23-88`：旧路径 MCP 适配器
- `tests/contract/test_rag_v1_contract.py:12-73`：5 个跨服务契约测试
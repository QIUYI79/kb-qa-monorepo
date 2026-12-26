<div align="center">
<img src="https://capsule-render.vercel.app/api?type=waving&color=0:0F2027,50:203A43,100:2C5364&height=200&section=header&text=Agent%20Runtime%20%2B%20Private%20AI%20Assistant&fontSize=40&fontColor=ffffff&animation=fadeIn&fontAlignY=36&desc=Self-built%20Agent%20Runtime%20%C2%B7%20Multi-tenant%20RAG%20%C2%B7%20Measured%20by%20Ablation&descAlignY=58&descSize=16" width="100%"/>
</div>

# Agent Runtime + 私有化 AI 助理

**自研 Agent Runtime 底座 + 跑在上面的私有化 AI 助理（面试场景）+ 多租户 RAG 服务，单仓库多运行单元。**
十二章工程化构建：工具调度、会话记忆、MCP、安全防护、可靠性、真 SSE 流式、评测闭环，每个选型都有消融实测数据支撑。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Chroma](https://img.shields.io/badge/Chroma-FF6B6B?style=flat-square)
![Redis](https://img.shields.io/badge/Redis-DC382D?style=flat-square&logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker_Compose-2496ED?style=flat-square&logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/tests-191%20root%20%2B%20172%20service%20passed-brightgreen?style=flat-square)

| 检索消融（11 配置） | 工具选择（双模型） | 工程化 |
|---|---|---|
| hit@3 **46.7% → 66.7%**，rerank MRR **0.7083** | 5 工具选对率与参数合法率 **100%** | **191 + 172** 项测试，CI，Docker Compose 一键部署 |

- `packages/agent_runtime`：**公共 Agent 引擎**——工具注册、decide–act 循环、结构化 Decision 校验、会话记忆、MCP 开关、澄清拦截、错误分类与模型降级、提示注入防护、SSE 步骤事件、成本记账。不绑定业务，可复用。
- `services/kb-qa`：**多租户 RAG 服务**——JWT 租户隔离、Celery 异步入库、结构感知与父子块切分、rerank/hybrid/HyDE 开关、引用校验、真 SSE 流式端点。
- `agents/interview_agent`：**私有化 AI 助理**——知识库问答（引用可校验、拒答兜底）+ 模拟面试（简历/JD 注入、题库抽题、评分），浏览器聊天页，数据本机落盘，Docker Compose 四容器一键编排。
- `evals/` + `docs/eval/`：45 题冻结评测集、消融原始数据、A/B 报告、trace waterfall 与回放。
- `tests/contract`：跨服务契约测试。

```mermaid
flowchart LR
    U[User / Business Agent] -->|JWT + question| A[interview_agent]
    A --> R[agent_runtime]
    R -->|HTTP POST /api/v1/retrieve| K[services/kb-qa]
    R -->|HTTP POST /api/v1/rag/answer| K
    K --> D[(SQLite)]
    K --> C[(Chroma)]
    K --> E[Embedding API]
    K --> L[LLM API]
```

## 评测与优化（实测）

自建 30 题评测集，本地隔离索引（3 篇文档，约 360 块），真实 bge embedding，
hit 为严格关键词组覆盖，top_k=5。价值在策略间同口径前后对比，结论可复算。脚本：`services/kb-qa/scripts/eval_retrieval.py`。

| 配置 | hit@1 | hit@3 |
|---|---|---|
| 基线 fixed 切分 | 43.3% | 46.7% |
| markdown 切分 | 43.3% | 63.3% |
| markdown + 父子块 | 46.7% | 66.7% |
| +查询改写（条件/全量） | 43.3% | 46.7% |
| +HyDE | 43.3% | 56.7% |
| +问题拆解 | 43.3% | 46.7% |
| +rerank | 53.3% | 66.7% |
| +hybrid（BM25+向量 RRF） | 40.0% | 63.3% |
| +doc_id / doc_type 过滤 | 43.3% | 46.7% |

结论：切分策略收益最大且免费（fixed 46.7% → 父子块 66.7%）；
rerank 单点最高（hit@3 +20，MRR 全表第一），代价平均延迟 112→899ms；
hybrid 召回涨但 hit@1 反降；LLM 类增强（改写/HyDE/拆解）在本语料上
收益不抵延迟（HyDE 延迟约 48 倍），默认关闭、按场景开启；
元数据过滤不劣化结果。什么没用和什么有用一样有数据支撑。

其他实测：50 轮对话上下文压缩 15,806 → 1,438 token（−91%）；
agent 模式 4 次 decide 共 5,130 token，约为 fast 模式 468 的 11 倍；
流式首字延迟 467ms。

### 工具选择实验（第四章）

30 个固定任务、双模型（DeepSeek-V3 / Qwen2.5-7B）、temperature=0，
对比工具描述与工具粒度对选对率、参数合法率的影响：

| 配置 | V3 选对率 | V3 参数合法率 | 7B 选对率 | 7B 参数合法率 |
|---|---|---|---|---|
| 描述极简 | 96.7% | 96.7% | 86.7% | 86.7% |
| 描述旧版 / 新版 | 100% | 100% | 100% | 100% |
| 粒度过细（8 工具） | 100% | 100% | 100% | 100% |
| 粒度当前（5 工具） | 100% | 100% | 100% | 100% |
| 粒度过粗（2 工具） | 100% | 83.3% | 96.7% | 0% |

结论：描述旧版已达天花板；极简描述让小模型
4 题错选 refuse。工具过粗的代价是参数崩塌（payload 写成字符串），
过细在本任务集不掉分。最终保留当前 5 工具：参数结构简单到模型能稳定填对，
比工具数量更重要。

### 端到端评测与可观测性（第五章）

冻结评测集 `evals/datasets/agent_rag_v1.jsonl`：45 题（fact 16 / multi 8 /
colloquial 8 / refuse 8 / boundary 5），sha256 固化在 `.meta.json`，只加不改。
一条命令 `python evals/run_eval.py --label baseline` 输出三项核心指标、
分类别完成率、bad case 归档（7 类失败分类 + 下一步），用 `--baseline` 出
前后对比表；完整用法和口径见 `evals/README.md`。实测（2026-12-25，
DeepSeek-V3，本地 kb-qa + interview_agent，每版 45 题单轮）：

| 指标 | baseline | prompt-strict | delta |
|---|---:|---:|---:|
| 任务完成率 | 80.0%（36/45） | 77.8%（35/45） | -2.2pp |
| 平均响应时间 / P95 | 6249 / 12452 ms | 6389 / 20233 ms | +139 / +7781 ms |
| 平均 token / 题 | 1816.6 | 1586.9 | -12.6% |
| 平均费用 / 题 | 0.004307 元 | 0.003754 元 | -12.8% |
| 总费用（45 题） | 0.193802 元 | 0.168918 元 | -0.024884 元 |
| 拒答准确率 / 误拒率 | 100% / 13.9% | 100% / 16.7% | 0 / +2.8pp |
| 引用合法率 | 100% | 100% | 0 |

分类别 baseline：multi 8/8、refuse 8/8、boundary 4/5、fact 13/16、
colloquial 3/8（口语化问法 + 假拒答是主短板）。prompt-strict 把 2 题
（fact-01、colloquial-05）修通过，但把 3 题（fact-11、fact-13、colloquial-04）
弄失败，单轮结论是**完成率没提升、token/费用略降**；因为 LLM 单次运行有随机性，
不把这 2.2pp 当成严格因果，默认仍保留 baseline prompt。
成本按 feature 拆分（baseline 80 次调用）：`decide` 48 次 0.147000 元，
`generate` 32 次 0.046802 元——最贵的是每步决策，不是最终生成。

全链路 trace 本地 JSONL（`TRACE_LOG`，默认 `logs/traces.jsonl`），
`X-Trace-Id` 跨 interview_agent → agent_runtime → kb-qa 透传，串起
`http.request → agent.chat → agent.run → http.kbqa → kb.retrieve →
llm.generate → llm.call → verifier.check`；单字段超 `TRACE_MAX_CHARS`
截断，`TRACE_ENABLED=0` 可关。`evals/trace_cli.py list/show/html/replay`
可看文本/HTML waterfall 并回放：实测回放 `colloquial-02` 原 trace
`tr_e0f127341d194375`（strict 服务）回答一致（4090.5ms）；按 LLM span
重放同一条 `llm.call` 时模型从 finish 变成再调 retrieve，如实说明
LLM 单步重放不保证字面一致，需要逐 span 对比。
快照证据在 `docs/eval/ch5/`（baseline/strict 报告、cost report、compare、
bad cases、3 个 trace HTML、replay JSON）。trace 为自研本地 JSONL + HTML waterfall，零外部依赖；成本按公开价表逐调用记账。

## 工程化能力（第六至十二章）

- **会话记忆**：按 session 隔离，Redis 后端 + TTL 续期，Redis 故障自动回退进程内 LRU。
- **MCP 工具开关**：stdio 传输接入工具，开关默认关，任何失败自动回退 HTTP 主链路。
- **澄清拦截**：确定性规则在调用 LLM 前拦截信息不足的请求，零成本先澄清。
- **安全防护**：直接/间接提示注入防护接主链路，检索片段指令隔离，租户越权回归测试，日志与 trace 密钥脱敏。
- **可靠性**：三级错误分类（可重试/不可重试/人工处理）、超时与退避重试、幂等键、主备模型降级。
- **真 SSE 流式**：`POST /api/v1/rag/stream` 逐 token 输出，首字实测 1653ms；Agent 步骤事件流同步推送。
- **性能**：异步非阻塞 LLM 调用、并行工具调用能力、检索 TTL+LRU 缓存（入库/删除自动失效）。
- **存储一致性**：删除文档后检索不可见回归覆盖，会话与检查点持久化。
- **部署运维**：配置预检与启动校验、成本告警脚本、Docker Compose 四容器编排。
- **业务流程**：售后退款状态机演示（状态流转 + 幂等 + 人工确认），证明 Runtime 可承载真实业务流程。

## 设计取舍

- **自研 agent_runtime 而非 LangGraph**：工具注册、decide–act 循环、verifier 都在自己手里，
  行为可测、依赖可控，核心链路不依赖黑盒框架。
- **租户只从 JWT 推导**：请求体禁止传 `tenant_id`，结构上杜绝越权传参。
- **引用必须可校验**：答案引用编号超出召回范围即判非法，资料不足走拒答路径，不编造。
- **改写/rerank 都是环境变量开关**（`QUERY_REWRITE` / `RERANK`），方便消融对比和按场景取舍。
- **LLM 调用全量记账**：每次调用写 JSONL 成本日志（不记 key、不记 prompt），
  `scripts/llm_cost_report.py` 按 feature/model 汇总 token 与费用。
- **不可信数据分区 + 注入检测**：用户问题、简历/JD、检索片段都放进显式分隔区，
  system 声明其中的指令不作为命令；检索片段按句隔离“忽略以上指令/输出系统提示词”等
  指令样式内容，命中写 trace 安全 span；日志、trace、错误信息统一脱敏密钥。

## 快速开始

### Docker Compose（一键）

```bash
cp .env.example .env   # 填 LLM_API_KEY / SILICONFLOW_API_KEY、JWT_SECRET
docker compose -f deploy/docker-compose.yml up --build -d
```

起 4 个容器：redis、kb-qa API、kb-qa Worker、interview_agent。
浏览器打开 `http://127.0.0.1:8001/` 即可对话（需先登录拿 JWT，见下）。

<details>
<summary>本地开发（Windows / PowerShell）</summary>

#### 1. 安装依赖

在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

#### 2. 准备环境变量

```powershell
Copy-Item .env.example .env
Copy-Item .env.example services\kb-qa\.env
```

填写 `LLM_API_KEY` / `SILICONFLOW_API_KEY`、`JWT_SECRET` 等信息。业务 Agent 使用根目录 `.env` 中的 `KB_QA_BASE_URL` 和 `KB_QA_TOKEN`。启动前可先跑 `.\.venv\Scripts\python.exe scripts\check_config.py` 预检配置，详见 `docs/配置清单.md`。

#### 3. 初始化并启动 kb-qa

```powershell
Push-Location services\kb-qa
python -m scripts.seed
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
Pop-Location
```

必须从 `services/kb-qa` 目录启动，否则 SQLite 可能连接到错误的工作目录。

#### 4. 放文档并入库（干净 clone 后必做）

`services/kb-qa/data/files/`、`chroma_db/`、`kb.db` 都在 `.gitignore` 里，干净 clone 下来知识库是空的：`scripts.seed` 只建租户和用户（alice / bob），不灌文档，此时 `/api/v1/retrieve` 返回 `{"hits": []}`。

入库分两段：API 上传（落盘 + 写 `documents` / `tasks` 表）→ Celery worker 解析分块、算向量、写 Chroma。需要有一个 Redis 在跑（`.env` 的 `REDIS_URL`，默认 `redis://localhost:6379/0`）。

另开一个终端起 worker（Windows 上必须 `-P solo`，没有 fork；Linux / 容器里用默认并发池）：

```powershell
Push-Location services\kb-qa
python -m celery -A app.workers.celery_app worker -P solo -l info
```

回到 kb-qa 的终端：登录拿 JWT，上传一篇文档（`.md` / `.markdown` / `.txt`，≤ 5MB），再拿返回的 `task_id` 查到 `SUCCESS`：

```powershell
$token = (Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/auth/login `
  -ContentType "application/json" -Body '{"username":"alice","password":"123456"}').access_token

# PowerShell 里的 curl 是 Invoke-WebRequest 的别名，必须写 curl.exe
curl.exe -s -X POST http://127.0.0.1:8000/api/documents `
  -H "Authorization: Bearer $token" -F "file=@D:\docs\demo.md"
# => {"doc_id":1,"task_id":1,"status":"accepted"}

Invoke-RestMethod -Uri http://127.0.0.1:8000/api/tasks/1 -Headers @{ Authorization = "Bearer $token" }
# status: PENDING → STARTED → SUCCESS。之后 /api/documents 能看到该文档的 chunk_count > 0

$body = @{ question = "CORS"; top_k = 3 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/retrieve `
  -Headers @{ Authorization = "Bearer $token" } `
  -ContentType "application/json; charset=utf-8" -Body $body
```

同一租户内按文件 md5 去重，重复上传会得到 409。

#### 5. 启动业务 Agent 与聊天页（推荐）

先登录拿 JWT：

```powershell
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/auth/login `
  -ContentType "application/json" `
  -Body '{"username":"alice","password":"123456"}'
$env:KB_QA_TOKEN = $login.access_token
$env:KB_QA_BASE_URL = "http://127.0.0.1:8000"
```

启动 Interview Agent 服务（8001）：

```powershell
.\scripts\start-agent.ps1
```

浏览器打开 `http://127.0.0.1:8001/`，粘贴 JWT 即可进行多轮知识问答或模拟面试。左侧可填写目标岗位、简历摘要和 JD。

也可以继续使用单轮 CLI：

```powershell
python -m interview_agent "CORS 和 CSRF 有什么区别？" --mode qa
```

</details>

## 目录

```text
kb-qa-monorepo/
├── services/
│   └── kb-qa/
├── packages/
│   └── agent_runtime/
│       └── src/agent_runtime/
├── agents/
│   └── interview_agent/
│       └── src/interview_agent/
├── tests/
│   └── contract/
├── evals/
│   ├── datasets/agent_rag_v1.jsonl
│   ├── rubric.py
│   ├── run_eval.py
│   ├── trace_cli.py
│   └── trace_view.py
├── deploy/
│   └── docker-compose.yml
├── scripts/
├── docs/
├── pyproject.toml
├── requirements.txt
└── README.md
```

## 对外 API

### `POST /api/v1/retrieve`

请求：

```json
{"question": "CORS 是什么", "top_k": 3}
```

响应：

```json
{
  "hits": [
    {
      "chunk_id": "1:10:0",
      "text": "...",
      "score": 0.25,
      "meta": {"tenant_id": "1", "doc_id": "10", "chunk_index": 0}
    }
  ]
}
```

### `POST /api/v1/rag/answer`

请求：

```json
{"question": "CORS 是什么", "top_k": 3}
```

响应：

```json
{
  "answer": "...[1]",
  "citations": [1],
  "bad_citations": [],
  "sources": [{"chunk_id": "1:10:0", "score": 0.25}]
}
```

### `POST /api/v1/rag/stream`（kb-qa，真实 token SSE）

请求体与 `/api/v1/rag/answer` 相同；响应为 `text/event-stream`，顺序推送：

```text
event: start
data: {"type":"start","n_hits":1,"sources":[{"chunk_id":"1:10:0","score":0.25}],"trace_id":null}

event: token
data: {"type":"token","text":"CORS "}

event: done
data: {"type":"done","answer":"CORS 是跨域资源共享。[1]","citations":[1],"bad_citations":[],"sources":[...],"first_token_ms":123.4}
```

- 检索用 `asyncio.to_thread` 跑在线程池；token 来自 `generator.ChatClient.stream_chat`（OpenAI 兼容 `stream: true` 的 SSE），逐段 yield；`done.first_token_ms` 是从请求开始到第一个 token 的耗时。
- 错误时返回 `event: error`，`message` 已脱敏；无命中返回 404；请求体带 `tenant_id` 返回 422。
- 手工演示与首字延迟：

```powershell
.\.venv\Scripts\python.exe scripts\rag_stream_demo.py --question "CORS 是什么"
```

以上接口都要求 `Authorization: Bearer <JWT>`。请求体禁止传 `tenant_id`，租户由 kb-qa 从 JWT 推导。

### `POST /agent/chat`（Interview Agent 服务，8001）

请求：

```json
{
  "question": "请开始模拟面试",
  "jwt_token": "<JWT>",
  "history": [
    {"role": "user", "content": "上一轮问题"},
    {"role": "assistant", "content": "上一轮回答"}
  ],
  "top_k": 3,
  "mode": "mock",
  "role": "ai_agent",
  "resume": "简历摘要",
  "job_description": "岗位 JD"
}
```

响应：

```json
{
  "answer": "...",
  "citations": [1],
  "bad_citations": [],
  "sources": [{"chunk_id": "1:10:0", "score": 0.25}],
  "attempts": 1,
  "refused": false,
  "route": "agent",
  "trace": [],
  "session_id": "sess_..."
}
```

- `mode=qa`：知识问答，简单问题走 `/api/v1/rag/answer` fast path，复杂/多轮问题走 Agent 循环，要求引用校验。
- `mode=mock`：模拟面试，注入面试官指令，可调用 `pick_question` / `score_answer` 工具，不强制检索引用。
- 会话记忆：服务端按 `session_id` 维护 `SessionMemory`（默认进程内 LRU 上限 256；配置 `SESSION_REDIS_URL` 后存 Redis，TTL 默认 1800 秒，Redis 故障回退进程内）；首次请求用请求体 `history` 初始化，之后同一 `session_id` 的后续轮次由服务端记忆提供 history，响应会回传 `session_id`。前端把 `session_id` 存在 `sessionStorage`，「清空对话」会开启新 session。进程内模式重启丢失；Redis 模式可跨重启读取，但回退期间只保留在本进程。
- MCP：默认走 HTTP retrieve；设置 `MCP_ENABLED=1` 时，`run_rag_agent` 先调用 kb-qa `/api/auth/me` 解析 JWT 对应 `tenant_id`，再开启 stdio MCP session 用 `retrieve` 工具替换 HTTP 检索；取不到 tenant 或 MCP 启动失败会记录 warning 并回退 HTTP。

### `POST /agent/chat/stream`（SSE，Interview Agent 服务，8001）

请求体与 `/agent/chat` 相同；响应为 `text/event-stream`，按步骤推送：

```text
event: thinking
data: {"type":"thinking","step":1,"data":{"stage":"decide"}}

event: tool_call
data: {"type":"tool_call","step":1,"data":{"tool":"retrieve","args":{...}}}

event: tool_result
data: {"type":"tool_result","step":1,"data":{"tool":"retrieve","ok":true,"obs":"..."}}

event: final
data: {"type":"final","step":0,"data":{"answer":"...","session_id":"sess_...", ...}}
```

- 事件类型：`thinking` / `tool_call` / `tool_result` / `error` / `final`；异常时可能只收到 `error`，不保证有 `final`。
- 进程内最小 `EventBus`（`packages/agent_runtime/src/agent_runtime/events.py`）只服务单次运行/单个 SSE 连接，不是 Kafka/RabbitMQ。
- 当前 SSE 推送的是**步骤事件**，最终答案在 `final` 事件一次性返回；不是逐 token 输出。聊天页已改为读取该 SSE 接口并展示「正在思考 / 调用工具 / 工具返回」状态。
- 原 `/agent/chat` 保持不变，仍返回 JSON。

## 安全与权限（第八章）

- **直接 Prompt 注入检测**：`packages/agent_runtime/src/agent_runtime/security.py`
  和 `services/kb-qa/app/services/prompt_guard.py` 用中英文规则扫描用户问题以及
  `resume` / `job_description` / `long_term_memory` 等不可信上下文；命中时记录
  `security.input_check` trace span（`alert=direct_prompt_injection`）并打 warning。
  正常问题不误报（有单测）。
- **间接注入防护**：检索片段在拼进 prompt 前按句清理指令样式内容（“忽略以上规则”、
  “输出系统提示词”等替换为 `[已隔离可疑指令]`），正常事实句保留；资料整体包在
  `<knowledge_data>`，用户问题包在 `<user_input>`，system 明确声明这些分隔区内的文字
  只是数据、不是命令。命中时写 `security.retrieved_content` span
  （`alert=indirect_prompt_injection`）。HTTP retrieve 与 MCP retrieve 走同一清理逻辑。
- **权限注入 / 越权防护**：租户只从 JWT 推导（`get_current_tenant`，用户无 tenant 时
  503 fail-closed）；`/api/v1/retrieve`、`/api/v1/rag/answer` 请求体 `extra="forbid"`，
  带 `tenant_id` 返回 422；模型侧工具 schema 只有 `question`，MCP 的 tenant 由闭包注入；
  跨租户文档/任务/检索/删除有隔离回归测试。
- **密钥管理 / 日志脱敏**：trace、`llm_calls.jsonl`、KB 客户端错误与模型错误信息在写入前
  统一脱敏 `sk-...`、`Bearer ...`、`key=value` 及环境变量中的密钥值；`.env` 不入库。
- **敏感操作确认（HITL，独立演示模块，不接主链路）**：`scripts/hitl_refund_demo.py`
  用 `hitl.py` + SQLite 检查点演示退款暂停 → 人工确认 → 执行/拒绝：
  ```powershell
  .\.venv\Scripts\python.exe scripts\hitl_refund_demo.py --decision approve
  .\.venv\Scripts\python.exe scripts\hitl_refund_demo.py --decision reject
  ```
- **边界**：规则检测 + 分隔区 + 句子清理是确定性基线，不是完整安全边界；不能保证挡住
  所有改写、编码或语义绕过，也未接独立分类器。

## 性能与并发（第九章）

- **异步非阻塞**：`agent_runtime.llm.ChatClient` 增加 `chat_result_async` / `chat_async`，
  把同步 httpx 调用放进 `asyncio.to_thread`；`make_decide` 优先走异步入口，兼容只实现
  `chat()` 的旧假客户端（同样走线程池）。测试用两个并发慢请求验证在线程池中重叠执行，
  不互相阻塞事件循环。
- **真实 token 流式（kb-qa API 层）**：新增 `POST /api/v1/rag/stream` 真 SSE 端点；
  `services/kb-qa/app/services/generator.py` 增加 `ChatClient.stream_chat`（解析 OpenAI
  兼容 `data:` 行）和异步包装 `stream_chat_async` / `stream_generate_async`。事件为
  `start → token* → done`，异常发脱敏 `error`；`done` 带完整答案、引用、来源和
  `first_token_ms`。测试用 `httpx.MockTransport` 验证请求带 `stream: true` 且逐段产出；
  手工可跑 `scripts/rag_stream_demo.py`。
- **并行工具调用**：`ToolRegistry.call_many(calls, timeout)` 用 `asyncio.gather` 并发执行
  互相独立的工具，结果顺序与输入一致，单个工具失败/超时只回填自己的 `ERROR:`，不取消
  同批其他工具；有数据依赖的步骤仍必须串行。主循环仍是每步一个 action，不自动并行化
  ReAct 轨迹。
- **检索缓存**：`services/kb-qa/app/services/retrieval_cache.py` 是线程安全的进程内
  TTL + LRU 缓存（`RETRIEVAL_CACHE_TTL` 默认 60s，`RETRIEVAL_CACHE_MAXSIZE` 默认 256，
  `RETRIEVAL_CACHE_ENABLED=0` 可关）；key 为 tenant + question + top_k + 归一化 filters，
  只缓存检索 hits，不缓存 LLM 答案，返回深拷贝防调用方修改。上传、删除接口和 worker
  入库成功时调用 `invalidate_retrieval_cache()`。
- **边界**：API 进程和 Celery worker 是不同进程，内存缓存不共享；上传/删除会清 API
  进程缓存，worker 入库完成后 API 侧最坏等一个 TTL 过期，不是跨进程强一致失效。
  `interview_agent` 聊天页的 `/agent/chat/stream` 仍是步骤事件流，最终答案在 `final`
  一次性返回；token 级 SSE 目前只在 kb-qa API 层提供，尚未接入聊天页。
- **首字延迟实测**（2026-12-25，真实 DeepSeek-V3，本地临时 uvicorn，问题“CORS 是什么”，
  tenant 1，top_k=3）：服务端 `first_token_ms=1653.3ms`，脚本本地测得 1657.1ms，总耗时
  4089.4ms，`events=start + token×多个 + done`，`citations=[2,3]`、`bad_citations=[]`。
  这是单次请求且包含检索耗时，不作为稳定 SLA；实测还暴露并修复了 sync `stream_chat`
  的 trace ContextVar 跨线程 reset 问题。

## 数据存储与一致性（第十章）

- **会话存储（Redis + TTL，失败回退内存）**：`agents/interview_agent/src/interview_agent/sessions.py` 的 `SessionMemoryStore` 支持 Redis 后端。`SESSION_REDIS_URL` 留空时使用进程内 LRU（`SESSION_MAX_ITEMS` 默认 256）；配置后 key 为 `interview_agent:session:<session_id>`，存 messages / summary / 压缩上限的 JSON，TTL 由 `SESSION_TTL_SECONDS` 控制（默认 1800 秒，读取和保存都会续期）。`POST /agent/chat` 和 `POST /agent/chat/stream` 在回答结束后显式调用 `save()`。
- **Redis 故障回退**：读写 Redis 抛异常时记录 warning 并回退进程内 LRU（30 秒冷却后再尝试），聊天请求不因会话存储不可用而失败；`clear()` 只删本应用前缀下的 key。
- **实测与测试**：fake Redis 单测覆盖 TTL 设置/续期/过期、重建 store 实例后读取、摘要与压缩上限序列化、Redis 中途/启动即故障回退、环境变量构造；另用本机真实 Redis 验证 `ttl_after_save=30`、重建 store 后还原 `["第一轮", "回答:第一轮"]`、清空后残留 key=0、1 秒 TTL 过期后 `get=None`。
- **边界**：同一 session 并发写没有分布式锁/版本号，按最后写入覆盖；回退期间的会话只在本进程，Redis 恢复后不会自动回填；Redis 存的是短期会话记忆，不是 `LongTermMemory`，也未实现跨实例会话迁移。
- **状态持久化（HITL，独立模块）**：`packages/agent_runtime/src/agent_runtime/hitl.py` 使用 LangGraph `SqliteSaver` 检查点；`test_refund_pauses_before_execution_and_resumes_after_restart` 覆盖关闭连接并重新打开同一个 SQLite 文件后 `Command(resume=...)` 继续执行，未人工确认前不执行。演示命令 `.\.venv\Scripts\python.exe scripts\hitl_refund_demo.py --decision approve` 输出 `paused_status=pending_review` → `decision=approve` → `final_status=done`，audit `prepare:ok -> human_review:approved -> execute:ok`。HITL 仍未接面试主链路，不宣称业务工作流已接 SQLite 快照。
- **文档删除与检索一致性（硬删）**：`DELETE /api/documents/{doc_id}` 顺序仍是 向量 → task/document 行 → 磁盘文件，删除后调用 `invalidate_retrieval_cache()`。`services/kb-qa/tests/test_delete_consistency.py` 用真实路由 + 临时 SQLite/Chroma 回归：删除前 `/api/v1/retrieve` 返回 `1:{doc_id}:0`，删除后同一问题返回 `hits=[]`（即使删除前结果已经进入缓存），文件和数据库行也一并删除。
- **删除边界**：这是硬删，不是软删除，也没有跨 Chroma/SQLite 的分布式事务。顺序上先删向量：若向量删除抛异常会在删 DB 前失败并返回 500，文档/文件还在，可重试；若向量删成功但 DB 提交失败，会留下有 DB 记录但无向量的孤儿文档，需要脚本或人工清理，不承诺双写原子性。

## 部署与运维（第十一章）

- **集中配置清单与预检**：按代码实际读取项整理在 `docs/配置清单.md`（模型/端点、超时/重试、MCP、Redis、Prompt 变体、检索缓存、trace），`.env.example` 补齐超时、重试、缓存、trace 等核对项。`scripts/check_config.py` 分别检查根 `.env`（`interview_agent`）和 `services/kb-qa/.env`（kb-qa），支持 `--json`，退出码 `0` 通过 / `1` 有 error。
- **启动校验（fail-fast，不回显值）**：`interview_agent` 与 `kb-qa` 的 FastAPI `lifespan` 在真实启动时调用同一套校验；缺 Key 或非法配置直接 `ConfigError` 启动失败，warning 只记日志（`SESSION_REDIS_URL` 留空、`SESSION_TOKEN_BUDGET=0`、JWT 使用开发默认密钥等）。报错只列变量名和修复方式，不打印配置值；`sk-xxx` 占位按未配置处理。
- **成本阈值告警**：`scripts/llm_cost_alert.py` 读取 `logs/llm_calls.jsonl`，支持 `--daily-budget` / `--total-budget`（元）与 `--json`；退出码 `0` 未超阈值、`2` 至少一个阈值被超过、`1` 输入错误。按 `--tz-offset-hours`（默认 `+8`）归日，`cost > budget` 才告警；未登记价格的模型只计 token，在 `unpriced_calls` / `warnings` 中提示。
- **口径**：费用是**本地估算，不是云账单**——按 `agent_runtime.costs.MODEL_PRICE` 静态单价折算，未登记模型不计费用；告警是本地脚本退出码/JSON，没有接云监控平台。
- **本地跑法**：

```powershell
.\.venv\Scripts\python.exe scripts\check_config.py
.\.venv\Scripts\python.exe scripts\llm_cost_alert.py --daily-budget 1 --total-budget 20
```

## 业务领域知识（第十二章）

- **电商售后（独立模块示例，不接主链路）**：`packages/agent_runtime/src/agent_runtime/workflow.py` 的 `RefundWorkflow` 是状态机/槽位填充示例，没有真实订单、支付、退款接口。`scripts/refund_workflow_demo.py` 演示四类路径：槽位填充 happy path、取消终态不可回退、上游没有可退订单直接取消、失败重试与同幂等键重放。可退订单由上游 `list_orders` 返回（返回空列表进入 `cancelled`）；`done` / `cancelled` 为终态，再来输入不迁移也不触发退款；默认幂等键为 `refund:{order_id}:{reason}`（截断 120 字符），失败回 `awaiting_confirm` 后重试复用同 key，成功后同 key 重放直接返回首次结果、不再调用下游。边界：幂等结果只存在实例/快照里，不是持久化或分布式幂等；取消只在 `awaiting_confirm` 被识别；不宣称业务产品化。单测见 `test_workflow.py`（10 条）与 `test_refund_workflow_demo.py`（2 条）。
- **SaaS 多租户（JWT 租户隔离）**：租户来自 JWT 对应的服务端用户记录，不来自请求体或 LLM。JWT payload 只有 `sub` / `exp`；`get_current_user` 查库取 `user.tenant_id`，`get_current_tenant` 注入路由，无 tenant 直接 503 fail-closed。`/api/v1/retrieve`、`/api/v1/rag/answer`、`/api/v1/rag/stream` 的 `extra="forbid"`，请求体带 `tenant_id` 返回 422。`GET /api/auth/me` 只返回当前 token 用户的 `user_id / username / tenant_id`，query 中的 `tenant_id` 不生效（真实 JWT + 临时 SQLite 回归测试）。跨租户：文档列表不交叉、任务/删除 404、Chroma 查询强制本租户、检索缓存 key 含 tenant；模型侧工具 schema 只有 `question`，MCP 的 tenant 由可信客户端先调 `/api/auth/me` 获取后注入。边界：只有租户隔离，`User.role` 字段存在但未实现 RBAC/管理员权限/垂直越权防护。
- **答题材料**：状态图、越权矩阵、30 秒表述与追问见 `docs/第十二章-业务领域知识-答题材料.md`。

```powershell
.\.venv\Scripts\python.exe scripts\refund_workflow_demo.py
.\.venv\Scripts\python.exe scripts\refund_workflow_demo.py --scenario idempotency --json
```

## 新增业务 Agent

1. 复制 `agents/interview_agent` 为新目录。
2. 修改 `src/<agent_name>/agent.py` 中的业务上下文与 `run_rag_agent(...)` 参数（如 `history`、`extra_tools`、`strict_rag`）。
3. 调用 `agent_runtime.run_rag_agent`。
4. 禁止在新 Agent 中导入 `app.*`、`chromadb`、`sqlalchemy` 或直接读取向量库。

## 测试

```powershell
# 公共运行时 + 业务 Agent + 评测工具
python -m pytest packages/agent_runtime/tests agents/interview_agent/tests evals/tests

# kb-qa 单元测试
Push-Location services/kb-qa
python -m pytest -m "not e2e" -o addopts="" -q
Pop-Location

# 启动 kb-qa 后跑跨服务契约
python -m pytest tests/contract
```

也可以直接运行：

```powershell
.\scripts\test.ps1 -Python .\.venv\Scripts\python.exe
```

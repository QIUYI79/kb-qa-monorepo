# kb-qa-monorepo

**多租户 RAG 平台 + 可复用 Agent Runtime + 面试 Agent，单仓库多运行单元。**
检索质量用自建评测集实测：hit@3 从基线 93.8% 优化至 100%（条件触发查询改写 + rerank），每一步都有消融数据和延迟代价。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Chroma](https://img.shields.io/badge/Chroma-FF6B6B?style=flat-square)
![Docker](https://img.shields.io/badge/Docker_Compose-2496ED?style=flat-square&logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/tests-160%2B_passed-brightgreen?style=flat-square)

- `services/kb-qa`：多租户 RAG HTTP 服务，负责文档、检索、RAG 回答、JWT 租户隔离和引用溯源。
- `packages/agent_runtime`：公共 Agent Python 包，负责规划、工具调度、循环、Prompt、verifier 和 `KbqaClient`。
- `agents/interview_agent`：第一个业务 Agent，负责面试场景上下文（简历/JD/题库/评分）、单文件聊天页和 HTTP 服务，通过 HTTP 调用 kb-qa。
- `tests/contract`：跨服务契约测试。
- `deploy/docker-compose.yml`：Redis、kb-qa API、kb-qa Worker、interview_agent 的一键编排。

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

自建 40 题评测集（事实 16 / 多跳 8 / 口语化 8 / 应拒答 8），同一评测集做消融对比。
语料与评测集均为自建，绝对值偏乐观，价值在前后对比。

| 配置 | hit@3 | 拒答准确率 | 引用合法率 | 正式题延迟 | 口语题延迟 |
|---|---|---|---|---|---|
| baseline（纯向量 top-3） | 93.8% | 100% | 100% | 4–5s | 4–5s |
| +查询改写（全量） | 96.9% | 100% | 94.7% | 9–13s | 9–13s |
| +查询改写（条件触发） | 96.9% | 100% | 95.2% | 3.5–5s | 7–12s |
| +rerank（宽召回 top-10 精排） | 100% | 100% | 100% | 9–11s | 13–15s |

结论：口语化提问是纯向量检索的弱项；查询改写救回召回但全量触发延迟翻倍，
改为条件触发后收益保留、正式题延迟回落；rerank 救回最后一道至 100%，
代价是每题多一次精排调用。延迟敏感场景用条件改写，准确率优先叠加 rerank。

其他实测：50 轮对话上下文压缩 15,806 → 1,438 token（−91%）；
agent 模式 4 次 decide 共 5,130 token，约为 fast 模式 468 的 11 倍；
流式首字延迟 467ms。

## 设计取舍

- **自研 agent_runtime 而非 LangGraph**：工具注册、decide–act 循环、verifier 都在自己手里，
  行为可测、依赖可控；代价是生态工具要自己接。面试可展开对比。
- **租户只从 JWT 推导**：请求体禁止传 `tenant_id`，结构上杜绝越权传参。
- **引用必须可校验**：答案引用编号超出召回范围即判非法，资料不足走拒答路径，不编造。
- **改写/rerank 都是环境变量开关**（`QUERY_REWRITE` / `RERANK`），方便消融对比和按场景取舍。
- **LLM 调用全量记账**：每次调用写 JSONL 成本日志（不记 key、不记 prompt），
  `scripts/llm_cost_report.py` 按 feature/model 汇总 token 与费用。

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

填写 `LLM_API_KEY` / `SILICONFLOW_API_KEY`、`JWT_SECRET` 等信息。业务 Agent 使用根目录 `.env` 中的 `KB_QA_BASE_URL` 和 `KB_QA_TOKEN`。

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

两个接口都要求 `Authorization: Bearer <JWT>`。请求体禁止传 `tenant_id`，租户由 kb-qa 从 JWT 推导。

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
  "trace": []
}
```

- `mode=qa`：知识问答，简单问题走 `/api/v1/rag/answer` fast path，复杂/多轮问题走 Agent 循环，要求引用校验。
- `mode=mock`：模拟面试，注入面试官指令，可调用 `pick_question` / `score_answer` 工具，不强制检索引用。
- `history` 当前由前端页面维护并随请求传入；刷新页面会清空，后续可在服务层扩展 `session_id` 持久化会话。

## 新增业务 Agent

1. 复制 `agents/interview_agent` 为新目录。
2. 修改 `src/<agent_name>/agent.py` 中的业务上下文与 `run_rag_agent(...)` 参数（如 `history`、`extra_tools`、`strict_rag`）。
3. 调用 `agent_runtime.run_rag_agent`。
4. 禁止在新 Agent 中导入 `app.*`、`chromadb`、`sqlalchemy` 或直接读取向量库。

## 测试

```powershell
# 公共运行时 + 业务 Agent
python -m pytest packages/agent_runtime/tests agents/interview_agent/tests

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

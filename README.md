# kb-qa-monorepo

单仓库、多运行单元的 Agent 平台：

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

## 快速开始

### 1. 安装依赖

在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### 2. 准备环境变量

```powershell
Copy-Item .env.example .env
Copy-Item .env.example services\kb-qa\.env
```

填写 `LLM_API_KEY` / `SILICONFLOW_API_KEY`、`JWT_SECRET` 等信息。业务 Agent 使用根目录 `.env` 中的 `KB_QA_BASE_URL` 和 `KB_QA_TOKEN`。

### 3. 初始化并启动 kb-qa

```powershell
Push-Location services\kb-qa
python -m scripts.seed
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
Pop-Location
```

必须从 `services/kb-qa` 目录启动，否则 SQLite 可能连接到错误的工作目录。

### 4. 放文档并入库（干净 clone 后必做）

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

### 5. 启动业务 Agent 与聊天页（推荐）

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

## Docker Compose

```powershell
docker compose -f deploy/docker-compose.yml up --build -d
```

- 起 4 个容器：`redis`（宿主机 6380 → 容器 6379，避让本机 6379）、`kb-qa-api`（8000）、`kb-qa-worker`、`interview-agent`（8001）。
- 数据靠 bind mount 复用宿主机的 `services/kb-qa/{kb.db,chroma_db,data}`：先在宿主机跑过第 2–4 步（key 填好、文档已入库），`up` 后容器里才有向量可查；空库 `/api/v1/retrieve` 同样是 `hits: []`。
- `interview-agent` 的 build context 是仓库根（它依赖 `packages/agent_runtime`），env 取根 `.env`；compose 把 `KB_QA_BASE_URL` 覆盖成 `http://kb-qa-api:8000`（容器里的 127.0.0.1 是它自己）。
- 停止：`docker compose -f deploy/docker-compose.yml down`（`redis_data` 命名卷保留）。

## 常见卡点（干净环境实测踩到的）

- 两个 `.env` 都要建（仓库根 + `services/kb-qa`）；key 没填，入库时 embedding 调不通，任务会到 `FAILURE`。
- kb-qa 必须从 `services/kb-qa` 目录启动（`DATABASE_URL=sqlite:///./kb.db` 是相对路径，换个目录启动会连到另一个新建的空库）。
- 干净 clone 没文档：不跑第 4 步，`/api/v1/retrieve` 永远 `hits: []`。
- Redis 没起 → 上传接口 503「任务队列不可用」；Windows 上 celery worker 必须 `-P solo`。
- 8000 / 8001 被占：`Get-NetTCPConnection -LocalPort 8000 -State Listen` 查占用进程。
- API 和 worker 是两个进程共用一份 `chroma_db`：worker 写入后，API 进程第一次 query 可能抛 chromadb `InternalError`（内存里的 HNSW 段还是旧的）。`app/core/vector_store.py` 已自动重置 client 并重试一次，日志会打一条 warning。
- 在仓库根跑 `.\scripts\test.ps1 -Python .\.venv\Scripts\python.exe`：`-Python` 传相对路径时脚本会按仓库根解析成绝对路径（否则进 `services/kb-qa` 后会 CommandNotFoundException）。

## 迁移说明

- 原 `kb-qa` 历史保留在本仓库提交记录中，代码已移动到 `services/kb-qa`。
- `services/kb-qa/app/agent` 暂时保留，仅用于旧 `/api/chat` 的兼容路径；新业务 Agent 不使用它。
- 新架构的 Agent 入口是 `agents/interview_agent`，知识访问只走 `/api/v1/*` HTTP 接口。
# kb-qa-monorepo

单仓库、多运行单元的 Agent 平台：

- `services/kb-qa`：多租户 RAG HTTP 服务，负责文档、检索、RAG 回答、JWT 租户隔离和引用溯源。
- `packages/agent_runtime`：公共 Agent Python 包，负责规划、工具调度、循环、Prompt、verifier 和 `KbqaClient`。
- `agents/interview_agent`：第一个业务 Agent，只写业务上下文，通过 HTTP 调用 kb-qa。
- `tests/contract`：跨服务契约测试。
- `deploy/docker-compose.yml`：kb-qa API、Worker、Redis 的一键编排。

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

### 4. 调用业务 Agent

先登录拿 JWT：

```powershell
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/auth/login `
  -ContentType "application/json" `
  -Body '{"username":"alice","password":"123456"}'
$env:KB_QA_TOKEN = $login.access_token
$env:KB_QA_BASE_URL = "http://127.0.0.1:8000"
python -m interview_agent "CORS 和 CSRF 有什么区别？"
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

## 新增业务 Agent

1. 复制 `agents/interview_agent` 为新目录。
2. 修改 `src/<agent_name>/agent.py` 中的业务上下文。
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
docker compose -f deploy/docker-compose.yml up --build
```

## 迁移说明

- 原 `kb-qa` 历史保留在本仓库提交记录中，代码已移动到 `services/kb-qa`。
- `services/kb-qa/app/agent` 暂时保留，仅用于旧 `/api/chat` 的兼容路径；新业务 Agent 不使用它。
- 新架构的 Agent 入口是 `agents/interview_agent`，知识访问只走 `/api/v1/*` HTTP 接口。
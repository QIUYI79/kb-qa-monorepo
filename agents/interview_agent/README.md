# interview-agent

第一个业务 Agent。业务代码只负责面试场景上下文（岗位、简历、JD、题库与评分工具）；检索、循环、verifier 和 HTTP 边界复用公共 `agent_runtime`。

## 能力

- `qa` 知识问答：走 kb-qa `/api/v1/rag/answer` 快路径（简单问题）或 Agent 工具循环（复杂/多轮问题），保留引用校验和 verifier retry。
- `mock` 模拟面试：注入「模拟面试官」指令，结合岗位 / 简历 / JD 一次问一题；可调用内置工具 `pick_question` 抽题、`score_answer` 做关键要点评分。
- 多轮对话：接收标准 `history`（`[{"role":"user","content":"..."}, ...]`），由 `agent_runtime` 注入决策 Prompt。
- 内置 12 道面试题（AI Agent / Python 后端 / 软件测试 / 通用行为面），带评分关键要点。

## 启动方式

先在仓库根目录启动 kb-qa（8000）：

```powershell
.\scripts\start-kb-qa.ps1
```

再启动 Interview Agent 服务（8001）：

```powershell
.\scripts\start-agent.ps1
```

浏览器打开 `http://127.0.0.1:8001/`，填入 kb-qa 登录得到的 JWT 即可聊天；左侧可切换「知识问答 / 模拟面试」，并填写岗位、简历、JD。

## CLI 调用

```powershell
$env:KB_QA_TOKEN = "<登录得到的 JWT>"
python -m interview_agent "CORS 和 CSRF 有什么区别？" --mode qa
```

模拟面试示例：

```powershell
python -m interview_agent "请开始模拟面试" --mode mock --role ai_agent --resume-file resume.txt --jd-file jd.txt
```

## HTTP API

`POST /agent/chat`

```json
{
  "question": "请开始模拟面试",
  "jwt_token": "<JWT>",
  "history": [],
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

当前会话历史由前端页面维护并随请求传入，刷新页面会清空；后续可以在服务层增加 `session_id` 持久化会话。
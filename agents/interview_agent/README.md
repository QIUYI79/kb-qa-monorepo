# interview-agent

第一个业务 Agent。业务代码只负责面试场景上下文（岗位、简历、JD、题库与评分工具）；检索、循环、verifier 和 HTTP 边界复用公共 `agent_runtime`。

## 能力

- `qa` 知识问答：走 kb-qa `/api/v1/rag/answer` 快路径（简单问题）或 Agent 工具循环（复杂/多轮问题），保留引用校验和 verifier retry。
- `mock` 模拟面试：注入「模拟面试官」指令，结合岗位 / 简历 / JD 一次问一题；可调用内置工具 `pick_question` 抽题、`score_answer` 做关键要点评分。
- 多轮对话：服务端按 `session_id` 维护 `SessionMemory`，首次用请求 `history` 初始化，后续由服务端注入决策 Prompt；配置 `SESSION_REDIS_URL` 时存 Redis（TTL 默认 1800 秒），Redis 不可用回退进程内 LRU。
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

启动时 `lifespan` 会校验根 `.env`（缺 LLM Key 或配置非法会直接启动失败，报错不回显值）；启动前也可单独跑 `scripts/check_config.py --service agent`，配置项见 `docs/配置清单.md`。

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
  "trace": [],
  "session_id": "sess_..."
}
```

## 会话记忆存储

- 默认：进程内 `OrderedDict` + LRU，单实例/测试使用；重启丢失。
- 启用 Redis：设置环境变量 `SESSION_REDIS_URL=redis://127.0.0.1:6379/0`（Compose 中指向 `redis:6379/0`），key 前缀 `interview_agent:session:`。
- `SESSION_TTL_SECONDS` 默认 `1800`，读取/保存会续期；`SESSION_MAX_ITEMS` 默认 `256`，控制进程内 LRU/回退容量。
- `POST /agent/chat` 与 `POST /agent/chat/stream` 回答结束后显式调用 `SessionMemoryStore.save()`；响应回传 `session_id`，前端存 `sessionStorage`，清空对话会开启新 session。
- Redis 读写异常时记录 warning 并回退进程内 LRU，不阻断聊天；回退期间的会话只在本进程，Redis 恢复后不会自动回填。
- 边界：同 session 并发写没有分布式锁/版本号，按最后写入覆盖；`LongTermMemory` 仍未接入 HTTP 服务。
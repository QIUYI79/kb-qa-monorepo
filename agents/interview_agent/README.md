# interview-agent

第一个业务 Agent。业务代码只负责传入问题和用户 JWT，公共运行时通过 HTTP 调用 kb-qa。

```powershell
$env:KB_QA_TOKEN = "<登录得到的 JWT>"
python -m interview_agent "CORS 和 CSRF 有什么区别？"
```

新增其他 Agent 时复制本目录，改 `agent.py` 中的业务上下文即可；不要复制检索、向量库或 Agent 循环代码。
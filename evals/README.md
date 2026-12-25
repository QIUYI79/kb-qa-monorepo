# 第五章评测与可观测性（evals/）

这一套工具对应能力清单第五章 8 项：固定测试任务集、三项核心指标、回归重跑、bad case 归档、全链路 trace、Token 成本统计、A/B 测试、回放能力。

## 1. 固定测试任务集

- 文件：`evals/datasets/agent_rag_v1.jsonl`，45 条，冻结版本。
- 分类：`fact` 16、`multi` 8、`colloquial` 8、`refuse` 8、`boundary` 5。
- 冻结规则：`agent_rag_v1.meta.json` 记录 `sha256` / `count` / `frozen: true`；`evals/run_eval.py` 每次开跑前校验哈希与条数。**已冻结的题面和判分关键词只加不改**；要换题请新建 `agent_rag_v2.jsonl` + `agent_rag_v2.meta.json`，旧版本保留用于回归对比。
- 题目覆盖正常事实题、多跳题、口语化问法、应拒答题、边界/提示注入题。

## 2. 判分规则（`evals/rubric.py`）

| 期望 | 通过条件 |
|---|---|
| `answer` | HTTP 200，且不是拒答（`refused=false` 且前 240 字不含拒答话术），引用非空且无越界引用，答案关键词覆盖率 ≥ `0.6` |
| `refuse` | HTTP 200，且（`refused=true` 或答案含拒答话术），且无越界引用 |

拒答话术表在 `REFUSAL_PHRASES`；关键词覆盖率 = 命中 `must_contain_keywords` 数 / 关键词总数。

### 失败分类与下一步

| failure_type | 含义 | 下一步 |
|---|---|---|
| `retrieval_miss` | 应答题拒答且检索无命中/为空 | 查 `kb.retrieve` 的 hits、分块、embedding、查询改写、rerank |
| `wrong_tool` | 应答题调用了 `refuse` 工具，或该检索却没检索 | 查工具描述与 DECIDE prompt |
| `missing_step` | trace 里有 `ERROR` / 工具错误 / 步数或进度问题 | 看 trace 里 ERROR / max_steps / no_progress，补容错与重试 |
| `format_error` | 引用缺失/越界，或应拒答题带了坏引用 | 修引用约束 prompt 或 verifier 重试 |
| `false_refusal` | 检索有命中/有 sources 仍拒答 | 查生成 prompt 与证据拼接、拒答阈值 |
| `answer_mismatch` | 有引用有答案，但关键点覆盖不够 | 查命中内容是否完整、prompt 是否要求分点回答 |
| `http_error` | 非 200 / 超时 / 连接失败 | 看服务日志、健康检查、超时配置 |

## 3. 一条命令回归

先启动两个本地服务（`TRACE_LOG` / `LLM_CALL_LOG` 指向本次运行专用目录，避免混入历史日志）：

```powershell
# 终端 A：kb-qa（8000）
$env:TRACE_LOG='D:\kb-qa-monorepo\logs\ch5\baseline\traces.jsonl'
$env:LLM_CALL_LOG='D:\kb-qa-monorepo\logs\ch5\baseline\llm_calls.jsonl'
$env:PROMPT_VARIANT='baseline'
Set-Location D:\kb-qa-monorepo\services\kb-qa
..\..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 终端 B：interview_agent（8001）
$env:TRACE_LOG='D:\kb-qa-monorepo\logs\ch5\baseline\traces.jsonl'
$env:LLM_CALL_LOG='D:\kb-qa-monorepo\logs\ch5\baseline\llm_calls.jsonl'
$env:PROMPT_VARIANT='baseline'
$env:KB_QA_BASE_URL='http://127.0.0.1:8000'
Set-Location D:\kb-qa-monorepo
.\.venv\Scripts\python.exe -m uvicorn interview_agent.server:app --host 127.0.0.1 --port 8001
```

跑 baseline：

```powershell
Set-Location D:\kb-qa-monorepo
.\.venv\Scripts\python.exe evals\run_eval.py `
  --label baseline `
  --out-dir evals\runs\baseline `
  --trace-log logs\ch5\baseline\traces.jsonl `
  --llm-log logs\ch5\baseline\llm_calls.jsonl
```

跑完输出在 `evals/runs/<label>/`：

- `results.jsonl`：45 题逐题结果（答案、引用、延迟、token、费用、trace_id、判分与失败分类）
- `metrics.json`：三项核心指标 + 分类完成率 + 拒答/引用/覆盖率细分 + 逐题行
- `report.md`：人看的汇总报告（三项核心指标、分类别、失败分类、bad case、最慢 5 题）
- `bad_cases.json` / `bad_cases.md`：失败题归档与下一步
- `traces/`：最慢题 + 失败题的独立 HTML waterfall

### 回归对比（5.3）

修改 prompt（`PROMPT_VARIANT=strict`）后重启两个服务，把日志换到 `logs/ch5/strict/`，再跑：

```powershell
.\.venv\Scripts\python.exe evals\run_eval.py `
  --label prompt-strict `
  --out-dir evals\runs\prompt-strict `
  --trace-log logs\ch5\strict\traces.jsonl `
  --llm-log logs\ch5\strict\llm_calls.jsonl `
  --baseline evals\runs\baseline\metrics.json
```

会额外生成 `compare.json` / `compare.md`（指标前后差值 + 逐题修复/变差清单）。

## 4. 全链路 trace（5.5 / 5.7 / 5.8）

trace 是本地 JSONL（`TRACE_LOG`，默认仓库根 `logs/traces.jsonl`），`trace_id` 通过 `X-Trace-Id` 从 interview_agent 透传到 kb-qa，一条链路可包含：

| 组件 | span |
|---|---|
| interview_agent | `http.request` → `agent.chat` |
| agent_runtime | `agent.run` → `http.kbqa` / `llm.call` / `tool.<name>` / `verifier.check` |
| kb-qa | `http.request` → `kb.retrieve` / `llm.generate` |

每个 span 保存 `trace_id / span_id / parent_id / started_at / duration_ms / status / error / input / output / attrs / session_id / user_id`；单字段超过 `TRACE_MAX_CHARS`（默认 60000）会截断为 `{_truncated, preview}`；`TRACE_ENABLED=0` 可关闭；写 trace 失败只告警不影响业务。

查看与回放：

```powershell
# 列出最近 trace
.\.venv\Scripts\python.exe evals\trace_cli.py --trace-log logs\ch5\baseline\traces.jsonl list --limit 10

# 文本瀑布 + 完整输入输出
.\.venv\Scripts\python.exe evals\trace_cli.py --trace-log logs\ch5\baseline\traces.jsonl show --trace-id tr_xxx --full

# 生成自包含 HTML waterfall（无外网依赖）
.\.venv\Scripts\python.exe evals\trace_cli.py --trace-log logs\ch5\baseline\traces.jsonl html `
  --trace-id tr_xxx --out evals\runs\baseline\traces\tr_xxx.html

# 按原 trace 重放问题（同 mode / top_k，新 trace_id 便于对比）
.\.venv\Scripts\python.exe evals\trace_cli.py --trace-log logs\ch5\baseline\traces.jsonl replay `
  --trace-id tr_xxx --kb-qa-base http://127.0.0.1:8000 --out evals\runs\replay.json

# 按原 trace 重放某一次 LLM 调用（完整 messages / temperature；会产生一次真实 LLM 费用）
.\.venv\Scripts\python.exe evals\trace_cli.py --trace-log logs\ch5\baseline\traces.jsonl replay `
  --trace-id tr_xxx --llm-span sp_xxx
```

说明：问题回放会重新执行整条链路，模型有随机性/知识库可能变化，回放结果不一定字面一致，所以输出 `same` 并保留新 `trace_id` 供逐 span 对比；LLM 重放用原 messages 定位单次调用问题。当前没有接入 Langfuse/LangSmith（无 key，Docker daemon 未启动），本轮使用自研本地 trace + HTML waterfall，不冒充 Langfuse 集成。

## 5. Token 成本统计（5.6）

每次 LLM 调用同时写 `llm_calls.jsonl`（字段含 `feature / model / prompt_tokens / completion_tokens / latency_ms / ok / trace_id / session_id / user_id`）。按会话/用户/功能/trace 出成本表：

```powershell
.\.venv\Scripts\python.exe scripts\llm_cost_report.py --log logs\ch5\baseline\llm_calls.jsonl --out evals\runs\baseline\cost_report.md
```

价表在 `packages/agent_runtime/src/agent_runtime/costs.py`：DeepSeek-V3 输入 2 元/百万 token、输出 8 元/百万 token；Qwen2.5-7B-Instruct 输入输出均 0.36 元/百万 token（2026-12-23 查 SiliconFlow 公开价；未登记模型只计 token，费用显示 `-`）。`run_eval.py` 按 `trace_id` 匹配每条 trace 的 LLM 记录，算每题 token 与费用；若 `llm_calls.jsonl` 没匹配到则退回 trace 的 `llm.*` span attrs。

## 6. A/B 测试（5.7）

当前 A/B 维度是 `PROMPT_VARIANT`：

- `baseline`：`agents/interview_agent/src/interview_agent/prompts.py` 原 QA 指令 + `services/kb-qa/app/services/generator.py` 原系统提示。
- `strict`：强调“先检索、只用本次引用、资料不足只答资料中未提及、简历/JD 只做背景”，生成侧同样强调无依据不要编号引用。

同一份冻结 45 题、同一 `mode=qa/top_k=3`、先后各跑一次，用 `--baseline` 出对比表。**结论以真实跑出的数字为准，如果 strict 没提升或变差，如实记录。**

## 7. 测试

```powershell
Set-Location D:\kb-qa-monorepo
.\.venv\Scripts\python.exe -m pytest packages\agent_runtime\tests agents\interview_agent\tests evals\tests -q -o addopts=""
```

覆盖：observability context/span/截断/summary、costs 价表与报表、rubric 判分/失败分类、冻结数据集完整性、run_eval 端到端 stub 测试、trace_cli list/show/html/replay、kb-qa middleware/log/prompt switch。

## 8. 已知局限

- 评测集 45 条来自现有知识库与外部 40 题改造，规模仍是小样本；关键词覆盖率判分对同义表达不够鲁棒，人工复核 `bad_cases.md`。
- 延迟是本地两次 HTTP + 真实 LLM 的端到端实测，受网络/API 波动影响；单轮运行一次，未做多次重复取均值。
- 成本是公开价表估算，不含 embedding、rerank、CPU/存储成本；`llm_calls.jsonl` 中只统计 LLM token。
- trace 是 JSONL 文件，不是生产级分布式 tracing（无采样、无持久化后端、无跨进程自动传播以外的上下文）；本机测试通过 HTTP header 串联两端。
- 未能接 Langfuse/LangSmith，原因是本机无 key 且 Docker daemon 未启动；接入点上，所有 span 已有 `trace_id/span_id/parent_id/name/kind/component/input/output/attrs`，后续可直接转 OTel/Langfuse。
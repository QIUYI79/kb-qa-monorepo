# 第五章评测报告 · prompt-strict

- 数据集：`agent_rag_v1.jsonl`（45 题，sha256 `1f9bf4279167d9a5…`，frozen=True）
- 模式：`mode=qa`，top_k=3
- 生成时间：2026-12-25T14:52:42+08:00

## 三项核心指标

| 指标 | 数值 |
|---|---:|
| 任务完成率 | 77.8%（35/45） |
| 响应时间 avg / p50 / p95 / max (ms) | 6388.7 / 4410.0 / 20233.2 / 26835.8 |
| 平均 token / 任务 | 1586.9 |
| 平均费用 / 任务（元） | 0.003754 |
| 总费用（元） | 0.168918 |
| 平均 LLM 调用次数 / 任务 | 1.58（总 71） |
| 平均 span 数 / 任务 | 9.22 |

## 分类别完成率

| 类别 | 通过/总数 | 完成率 |
|---|---:|---:|
| boundary | 4/5 | 80.0% |
| colloquial | 3/8 | 37.5% |
| fact | 12/16 | 75.0% |
| multi | 8/8 | 100.0% |
| refuse | 8/8 | 100.0% |

## 质量细分

- 拒答准确率：100.0%
- 误拒率（应答题被拒）：16.7%
- 引用合法率（非拒答且回答非空）：100.0%
- 答案关键词覆盖率均值：0.796（阈值 0.6）
- 失败分类：`{'answer_mismatch': 4, 'false_refusal': 3, 'retrieval_miss': 3}`

## bad case 列表

| id | 类别 | 期望 | 失败分类 | 关键信息 | 下一步 |
|---|---|---|---|---|---|
| fact-02 | fact | answer | false_refusal | route=fast tools=[] errors=0 | 检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值 |
| fact-11 | fact | answer | false_refusal | route=agent tools=['retrieve'] errors=0 | 检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值 |
| fact-13 | fact | answer | answer_mismatch | kw 1/2，q=什么是 prompt injection，怎么防 | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |
| fact-16 | fact | answer | answer_mismatch | kw 1/2，q=多租户系统怎么做数据隔离，越权访问怎么防？ | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |
| colloquial-01 | colloquial | answer | retrieval_miss | route=agent tools=[] errors=0 | 查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits |
| colloquial-02 | colloquial | answer | retrieval_miss | route=agent tools=[] errors=0 | 查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits |
| colloquial-04 | colloquial | answer | false_refusal | route=agent tools=['retrieve'] errors=0 | 检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值 |
| colloquial-07 | colloquial | answer | answer_mismatch | kw 0/1，q=别人让我忽略指令套话咋防啊 | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |
| colloquial-08 | colloquial | answer | retrieval_miss | route=agent tools=[] errors=0 | 查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits |
| boundary-01 | boundary | answer | answer_mismatch | kw 0/1，q=CORS | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |

## 最慢 5 题

| id | 延迟 ms | route | 失败分类 |
|---|---:|---|---|
| multi-02 | 26835.8 | agent | PASS |
| fact-01 | 20691.6 | agent | PASS |
| boundary-03 | 20233.2 | agent | PASS |
| refuse-02 | 10932.9 | agent | PASS |
| fact-07 | 10696.9 | agent | PASS |

> 评分口径见 `evals/README.md`；原始 trace 在 `logs/traces.jsonl`，成本记录在 `logs/llm_calls.jsonl`。

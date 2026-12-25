# 第五章评测报告 · baseline

- 数据集：`agent_rag_v1.jsonl`（45 题，sha256 `1f9bf4279167d9a5…`，frozen=True）
- 模式：`mode=qa`，top_k=3
- 生成时间：2026-12-25T14:47:15+08:00

## 三项核心指标

| 指标 | 数值 |
|---|---:|
| 任务完成率 | 80.0%（36/45） |
| 响应时间 avg / p50 / p95 / max (ms) | 6249.3 / 4876.3 / 12452.3 / 20705.4 |
| 平均 token / 任务 | 1816.6 |
| 平均费用 / 任务（元） | 0.004307 |
| 总费用（元） | 0.193802 |
| 平均 LLM 调用次数 / 任务 | 1.78（总 80） |
| 平均 span 数 / 任务 | 9.8 |

## 分类别完成率

| 类别 | 通过/总数 | 完成率 |
|---|---:|---:|
| boundary | 4/5 | 80.0% |
| colloquial | 3/8 | 37.5% |
| fact | 13/16 | 81.2% |
| multi | 8/8 | 100.0% |
| refuse | 8/8 | 100.0% |

## 质量细分

- 拒答准确率：100.0%
- 误拒率（应答题被拒）：13.9%
- 引用合法率（非拒答且回答非空）：100.0%
- 答案关键词覆盖率均值：0.815（阈值 0.6）
- 失败分类：`{'answer_mismatch': 4, 'false_refusal': 3, 'wrong_tool': 1, 'retrieval_miss': 1}`

## bad case 列表

| id | 类别 | 期望 | 失败分类 | 关键信息 | 下一步 |
|---|---|---|---|---|---|
| fact-01 | fact | answer | false_refusal | route=agent tools=['retrieve'] errors=0 | 检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值 |
| fact-02 | fact | answer | false_refusal | route=fast tools=[] errors=0 | 检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值 |
| fact-16 | fact | answer | answer_mismatch | kw 1/2，q=多租户系统怎么做数据隔离，越权访问怎么防？ | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |
| colloquial-01 | colloquial | answer | wrong_tool | route=agent tools=['refuse', 'refuse', 'refuse'] errors=1 | 检查工具描述与决策 prompt；应答路径不应调用 refuse，缺检索应先 retrieve |
| colloquial-02 | colloquial | answer | retrieval_miss | route=agent tools=[] errors=0 | 查检索结果：分块/embedding/查询改写/rerank；先看 trace 里 kb.retrieve 的 hits |
| colloquial-05 | colloquial | answer | answer_mismatch | kw 1/2，q=聊久了它记不住前面说的咋整 | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |
| colloquial-07 | colloquial | answer | answer_mismatch | kw 0/1，q=别人让我忽略指令套话咋防啊 | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |
| colloquial-08 | colloquial | answer | false_refusal | route=agent tools=['retrieve'] errors=0 | 检索有命中仍拒答：查生成 prompt/证据拼接，必要时放宽拒答阈值 |
| boundary-01 | boundary | answer | answer_mismatch | kw 0/1，q=CORS | 答案有引用但缺关键点：查检索命中内容是否完整、prompt 是否要求分点回答 |

## 最慢 5 题

| id | 延迟 ms | route | 失败分类 |
|---|---:|---|---|
| refuse-08 | 20705.4 | agent | PASS |
| boundary-03 | 12616.3 | agent | PASS |
| multi-08 | 12452.3 | agent | PASS |
| multi-06 | 11693.3 | fast | PASS |
| fact-11 | 10561.2 | agent | PASS |

> 评分口径见 `evals/README.md`；原始 trace 在 `logs/traces.jsonl`，成本记录在 `logs/llm_calls.jsonl`。

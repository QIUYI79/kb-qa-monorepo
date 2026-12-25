# 回归对比 · baseline → prompt-strict

- baseline：`evals\runs\baseline\metrics.json`

| 指标 | baseline | 当前 | delta |
|---|---:|---:|---:|
| 任务完成率 | 80.0% | 77.8% | -2.2%（下降） |
| 拒答准确率 | 100.0% | 100.0% | +0.0%（持平） |
| 误拒率 | 13.9% | 16.7% | +2.8%（上升） |
| 引用合法率 | 100.0% | 100.0% | +0.0%（持平） |
| 关键词覆盖率 | 0.815 | 0.796 | -0.019（下降） |
| 平均延迟 | 6249.3ms | 6388.7ms | +139.4ms（上升） |
| P95 延迟 | 12452.3ms | 20233.2ms | +7780.9ms（上升） |
| 平均 token/题 | 1816.6 | 1586.9 | -229.7（下降） |
| 平均费用/题 | 0.004307元 | 0.003754元 | -0.000553元（下降） |
| LLM 调用总数 | 80 | 71 | -9（下降） |

## 逐题变化

- 修复（fail→pass）：2 题 ['fact-01', 'colloquial-05']
- 变差（pass→fail）：3 题 ['fact-11', 'fact-13', 'colloquial-04']
- 仍失败：7 题 ['fact-02', 'fact-16', 'colloquial-01', 'colloquial-02', 'colloquial-07', 'colloquial-08', 'boundary-01']
- 仍通过：33 题

### 变差明细

| id | baseline | 当前 | 当前失败分类 |
|---|---|---|---|
| fact-11 | PASS | FAIL | false_refusal |
| fact-13 | PASS | FAIL | answer_mismatch |
| colloquial-04 | PASS | FAIL | false_refusal |

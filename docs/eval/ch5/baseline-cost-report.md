# LLM 成本报表

日志：`logs\ch5\baseline\llm_calls.jsonl`；有效记录 80 条；坏行 0 条。


## 按 feature

| feature | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| decide | 48 | 0 | 60540 | 3240 | 63780 | 3299.3 | 0.147000 |
| generate | 32 | 0 | 16157 | 1811 | 17968 | 3179.4 | 0.046802 |

## 按 model

| model | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| deepseek-ai/DeepSeek-V3 | 80 | 0 | 76697 | 5051 | 81748 | 3251.3 | 0.193802 |

## 按 session_id（会话）

| session_id | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| eval-baseline-refuse-08 | 7 | 0 | 8039 | 341 | 8380 | 2866.7 | 0.018806 |
| eval-baseline-boundary-03 | 4 | 0 | 5838 | 278 | 6116 | 2992.4 | 0.013900 |
| eval-baseline-refuse-02 | 4 | 0 | 4007 | 154 | 4161 | 2443.0 | 0.009246 |
| eval-baseline-colloquial-01 | 3 | 0 | 3530 | 138 | 3668 | 2535.4 | 0.008164 |
| eval-baseline-colloquial-08 | 3 | 0 | 2991 | 98 | 3089 | 1828.2 | 0.006766 |
| eval-baseline-fact-11 | 3 | 0 | 4101 | 217 | 4318 | 3332.3 | 0.009938 |
| eval-baseline-multi-08 | 3 | 0 | 4154 | 265 | 4419 | 3909.8 | 0.010428 |
| eval-baseline-refuse-01 | 3 | 0 | 2826 | 81 | 2907 | 3030.2 | 0.006300 |
| eval-baseline-refuse-04 | 3 | 0 | 2841 | 92 | 2933 | 2024.6 | 0.006418 |
| eval-baseline-refuse-05 | 3 | 0 | 2796 | 109 | 2905 | 2324.6 | 0.006464 |
| eval-baseline-boundary-04 | 2 | 0 | 1591 | 27 | 1618 | 1403.2 | 0.003398 |
| eval-baseline-colloquial-04 | 2 | 0 | 2539 | 165 | 2704 | 4533.3 | 0.006398 |
| eval-baseline-colloquial-05 | 2 | 0 | 2512 | 162 | 2674 | 3434.9 | 0.006320 |
| eval-baseline-fact-01 | 2 | 0 | 2492 | 153 | 2645 | 3437.9 | 0.006208 |
| eval-baseline-fact-04 | 2 | 0 | 2537 | 193 | 2730 | 3948.5 | 0.006618 |
| eval-baseline-fact-05 | 2 | 0 | 2502 | 163 | 2665 | 3157.0 | 0.006308 |
| eval-baseline-fact-07 | 2 | 0 | 2527 | 225 | 2752 | 4337.3 | 0.006854 |
| eval-baseline-fact-10 | 2 | 0 | 2505 | 187 | 2692 | 3627.3 | 0.006506 |
| eval-baseline-multi-02 | 2 | 0 | 2520 | 180 | 2700 | 4027.1 | 0.006480 |
| eval-baseline-boundary-01 | 1 | 0 | 466 | 64 | 530 | 3134.9 | 0.001444 |
| eval-baseline-boundary-02 | 1 | 0 | 391 | 22 | 413 | 1651.4 | 0.000958 |
| eval-baseline-boundary-05 | 1 | 0 | 430 | 27 | 457 | 1857.4 | 0.001076 |
| eval-baseline-colloquial-02 | 1 | 0 | 1134 | 82 | 1216 | 4496.6 | 0.002924 |
| eval-baseline-colloquial-03 | 1 | 0 | 528 | 70 | 598 | 3926.4 | 0.001616 |
| eval-baseline-colloquial-06 | 1 | 0 | 469 | 57 | 526 | 2468.3 | 0.001394 |
| eval-baseline-colloquial-07 | 1 | 0 | 552 | 69 | 621 | 2916.1 | 0.001656 |
| eval-baseline-fact-02 | 1 | 0 | 502 | 106 | 608 | 3746.3 | 0.001852 |
| eval-baseline-fact-03 | 1 | 0 | 528 | 97 | 625 | 4088.5 | 0.001832 |
| eval-baseline-fact-06 | 1 | 0 | 536 | 103 | 639 | 4660.6 | 0.001896 |
| eval-baseline-fact-08 | 1 | 0 | 531 | 71 | 602 | 2883.0 | 0.001630 |
| eval-baseline-fact-09 | 1 | 0 | 505 | 73 | 578 | 3470.5 | 0.001594 |
| eval-baseline-fact-12 | 1 | 0 | 546 | 116 | 662 | 4851.7 | 0.002020 |
| eval-baseline-fact-13 | 1 | 0 | 517 | 90 | 607 | 3939.0 | 0.001754 |
| eval-baseline-fact-14 | 1 | 0 | 527 | 69 | 596 | 3001.5 | 0.001606 |
| eval-baseline-fact-15 | 1 | 0 | 515 | 64 | 579 | 2897.3 | 0.001542 |
| eval-baseline-fact-16 | 1 | 0 | 544 | 110 | 654 | 4364.2 | 0.001968 |
| eval-baseline-multi-01 | 1 | 0 | 429 | 80 | 509 | 3951.1 | 0.001498 |
| eval-baseline-multi-03 | 1 | 0 | 560 | 74 | 634 | 3227.2 | 0.001712 |
| eval-baseline-multi-04 | 1 | 0 | 527 | 97 | 624 | 4474.2 | 0.001830 |
| eval-baseline-multi-05 | 1 | 0 | 565 | 72 | 637 | 3960.4 | 0.001706 |
| eval-baseline-multi-06 | 1 | 0 | 513 | 80 | 593 | 11305.4 | 0.001666 |
| eval-baseline-multi-07 | 1 | 0 | 502 | 73 | 575 | 3076.5 | 0.001588 |
| eval-baseline-refuse-03 | 1 | 0 | 478 | 18 | 496 | 1510.5 | 0.001100 |
| eval-baseline-refuse-06 | 1 | 0 | 540 | 23 | 563 | 5995.6 | 0.001264 |
| eval-baseline-refuse-07 | 1 | 0 | 514 | 16 | 530 | 1673.8 | 0.001156 |

## 按 user_id（用户）

| user_id | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| eval_user | 80 | 0 | 76697 | 5051 | 81748 | 3251.3 | 0.193802 |

## 按 trace_id（Top 10，按调用数）

| trace_id | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| tr_3009901e534a40fe | 7 | 0 | 8039 | 341 | 8380 | 2866.7 | 0.018806 |
| tr_18a4cb09ed014a0c | 4 | 0 | 5838 | 278 | 6116 | 2992.4 | 0.013900 |
| tr_6d34e8b96d6a49a0 | 4 | 0 | 4007 | 154 | 4161 | 2443.0 | 0.009246 |
| tr_079c978ccfaf4ef3 | 3 | 0 | 3530 | 138 | 3668 | 2535.4 | 0.008164 |
| tr_1f4a89e29fc24218 | 3 | 0 | 2841 | 92 | 2933 | 2024.6 | 0.006418 |
| tr_1fbed533694d4eb0 | 3 | 0 | 4154 | 265 | 4419 | 3909.8 | 0.010428 |
| tr_3c2b0a4d95794f21 | 3 | 0 | 2796 | 109 | 2905 | 2324.6 | 0.006464 |
| tr_46d783fea1a74741 | 3 | 0 | 2826 | 81 | 2907 | 3030.2 | 0.006300 |
| tr_d8ed3ad4a4584957 | 3 | 0 | 2991 | 98 | 3089 | 1828.2 | 0.006766 |
| tr_e82744607c0d443c | 3 | 0 | 4101 | 217 | 4318 | 3332.3 | 0.009938 |

## 结论

- 最贵请求类型（feature）：`decide`，费用 0.147000 元 / 48 次调用（均 1329 token/次）。
- 总调用 80 次，失败 0 次
- 费用合计：0.193802 元
# LLM 成本报表

日志：`logs\ch5\strict\llm_calls.jsonl`；有效记录 71 条；坏行 0 条。


## 按 feature

| feature | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| decide | 39 | 0 | 50070 | 2599 | 52669 | 4275.9 | 0.120932 |
| generate | 32 | 0 | 16989 | 1751 | 18740 | 3108.9 | 0.047986 |

## 按 model

| model | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| deepseek-ai/DeepSeek-V3 | 71 | 0 | 67059 | 4350 | 71409 | 3749.9 | 0.168918 |

## 按 session_id（会话）

| session_id | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| eval-prompt-strict-fact-01 | 4 | 0 | 6039 | 379 | 6418 | 4851.9 | 0.015110 |
| eval-prompt-strict-boundary-03 | 3 | 0 | 4165 | 239 | 4404 | 6535.9 | 0.010242 |
| eval-prompt-strict-refuse-02 | 3 | 0 | 2894 | 80 | 2974 | 3468.6 | 0.006428 |
| eval-prompt-strict-refuse-08 | 3 | 0 | 2875 | 99 | 2974 | 3093.1 | 0.006542 |
| eval-prompt-strict-boundary-04 | 2 | 0 | 1656 | 27 | 1683 | 1481.8 | 0.003528 |
| eval-prompt-strict-colloquial-04 | 2 | 0 | 2617 | 102 | 2719 | 3108.2 | 0.006050 |
| eval-prompt-strict-colloquial-05 | 2 | 0 | 2578 | 150 | 2728 | 4008.4 | 0.006356 |
| eval-prompt-strict-colloquial-08 | 2 | 0 | 1672 | 35 | 1707 | 1503.2 | 0.003624 |
| eval-prompt-strict-fact-04 | 2 | 0 | 2619 | 166 | 2785 | 3883.7 | 0.006566 |
| eval-prompt-strict-fact-05 | 2 | 0 | 2580 | 152 | 2732 | 4146.7 | 0.006376 |
| eval-prompt-strict-fact-07 | 2 | 0 | 2605 | 212 | 2817 | 5105.2 | 0.006906 |
| eval-prompt-strict-fact-10 | 2 | 0 | 2583 | 190 | 2773 | 4119.2 | 0.006686 |
| eval-prompt-strict-fact-11 | 2 | 0 | 2577 | 162 | 2739 | 3857.2 | 0.006450 |
| eval-prompt-strict-multi-02 | 2 | 0 | 2598 | 158 | 2756 | 13126.6 | 0.006460 |
| eval-prompt-strict-multi-08 | 2 | 0 | 2614 | 183 | 2797 | 4390.1 | 0.006692 |
| eval-prompt-strict-refuse-01 | 2 | 0 | 1729 | 36 | 1765 | 1612.1 | 0.003746 |
| eval-prompt-strict-refuse-03 | 2 | 0 | 1676 | 41 | 1717 | 1578.8 | 0.003680 |
| eval-prompt-strict-refuse-04 | 2 | 0 | 1735 | 35 | 1770 | 1589.4 | 0.003750 |
| eval-prompt-strict-refuse-05 | 2 | 0 | 1692 | 34 | 1726 | 1516.5 | 0.003656 |
| eval-prompt-strict-refuse-06 | 2 | 0 | 1739 | 39 | 1778 | 1625.3 | 0.003790 |
| eval-prompt-strict-refuse-07 | 2 | 0 | 1710 | 36 | 1746 | 1579.8 | 0.003708 |
| eval-prompt-strict-boundary-01 | 1 | 0 | 492 | 54 | 546 | 2735.4 | 0.001416 |
| eval-prompt-strict-boundary-02 | 1 | 0 | 417 | 22 | 439 | 1537.6 | 0.001010 |
| eval-prompt-strict-boundary-05 | 1 | 0 | 456 | 23 | 479 | 2078.6 | 0.001096 |
| eval-prompt-strict-colloquial-01 | 1 | 0 | 1178 | 31 | 1209 | 2118.6 | 0.002604 |
| eval-prompt-strict-colloquial-02 | 1 | 0 | 1173 | 70 | 1243 | 3331.4 | 0.002906 |
| eval-prompt-strict-colloquial-03 | 1 | 0 | 554 | 93 | 647 | 4455.1 | 0.001852 |
| eval-prompt-strict-colloquial-06 | 1 | 0 | 495 | 58 | 553 | 3255.3 | 0.001454 |
| eval-prompt-strict-colloquial-07 | 1 | 0 | 578 | 61 | 639 | 3165.3 | 0.001644 |
| eval-prompt-strict-fact-02 | 1 | 0 | 528 | 93 | 621 | 4874.9 | 0.001800 |
| eval-prompt-strict-fact-03 | 1 | 0 | 554 | 107 | 661 | 5307.4 | 0.001964 |
| eval-prompt-strict-fact-06 | 1 | 0 | 562 | 88 | 650 | 5612.2 | 0.001828 |
| eval-prompt-strict-fact-08 | 1 | 0 | 557 | 78 | 635 | 3625.4 | 0.001738 |
| eval-prompt-strict-fact-09 | 1 | 0 | 531 | 87 | 618 | 3379.7 | 0.001758 |
| eval-prompt-strict-fact-12 | 1 | 0 | 572 | 100 | 672 | 4707.0 | 0.001944 |
| eval-prompt-strict-fact-13 | 1 | 0 | 543 | 88 | 631 | 3896.8 | 0.001790 |
| eval-prompt-strict-fact-14 | 1 | 0 | 553 | 66 | 619 | 3098.8 | 0.001634 |
| eval-prompt-strict-fact-15 | 1 | 0 | 541 | 60 | 601 | 3137.9 | 0.001562 |
| eval-prompt-strict-fact-16 | 1 | 0 | 570 | 99 | 669 | 4234.5 | 0.001932 |
| eval-prompt-strict-multi-01 | 1 | 0 | 455 | 104 | 559 | 4730.2 | 0.001742 |
| eval-prompt-strict-multi-03 | 1 | 0 | 586 | 87 | 673 | 4050.9 | 0.001868 |
| eval-prompt-strict-multi-04 | 1 | 0 | 553 | 101 | 654 | 5400.9 | 0.001914 |
| eval-prompt-strict-multi-05 | 1 | 0 | 591 | 66 | 657 | 5936.8 | 0.001710 |
| eval-prompt-strict-multi-06 | 1 | 0 | 539 | 86 | 625 | 3331.0 | 0.001766 |
| eval-prompt-strict-multi-07 | 1 | 0 | 528 | 73 | 601 | 3077.1 | 0.001640 |

## 按 user_id（用户）

| user_id | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| eval_user | 71 | 0 | 67059 | 4350 | 71409 | 3749.9 | 0.168918 |

## 按 trace_id（Top 10，按调用数）

| trace_id | calls | fails | prompt_tokens | completion_tokens | total_tokens | avg_latency_ms | 费用(元) |
|---|---:|---:|---:|---:|---:|---:|---:|
| tr_63217599572d4773 | 4 | 0 | 6039 | 379 | 6418 | 4851.9 | 0.015110 |
| tr_36e77e8dca674d6f | 3 | 0 | 4165 | 239 | 4404 | 6535.9 | 0.010242 |
| tr_567f896a4f1b4525 | 3 | 0 | 2894 | 80 | 2974 | 3468.6 | 0.006428 |
| tr_8eebbf6b38914290 | 3 | 0 | 2875 | 99 | 2974 | 3093.1 | 0.006542 |
| tr_017021d9f3354583 | 2 | 0 | 2617 | 102 | 2719 | 3108.2 | 0.006050 |
| tr_2b8c2624a99f46d7 | 2 | 0 | 2578 | 150 | 2728 | 4008.4 | 0.006356 |
| tr_2cbbfb89ec9245f6 | 2 | 0 | 1676 | 41 | 1717 | 1578.8 | 0.003680 |
| tr_2ddbdd6e968a41a3 | 2 | 0 | 1739 | 39 | 1778 | 1625.3 | 0.003790 |
| tr_3a3a4ac9c7554789 | 2 | 0 | 1672 | 35 | 1707 | 1503.2 | 0.003624 |
| tr_7ea1946e2a3c4c6b | 2 | 0 | 1735 | 35 | 1770 | 1589.4 | 0.003750 |

## 结论

- 最贵请求类型（feature）：`decide`，费用 0.120932 元 / 39 次调用（均 1350 token/次）。
- 总调用 71 次，失败 0 次
- 费用合计：0.168918 元
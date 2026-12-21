"""agent/router: 动态降级。单意图问题跳过 LLM 决策，直接走快路径。

为什么用规则而不是让 LLM 判断：
判断本身要一次 LLM 调用，那"省下来的延迟"就被判断消耗掉了。
规则成本为 0，且可解释。
"""

MULTI_HOP_MARKERS = ("比较", "区别", "分别", "各自", "以及", "还有",
                     "同时", "列出所有", "哪些不同", "相比", "各自")


def is_simple(question: str) -> bool:
    q = (question or "").strip()
    if not q:
        return True
    if len(q) > 40:
        return False
    if q.count("?") + q.count("？") > 1:
        return False
    if any(m in q for m in MULTI_HOP_MARKERS):
        return False
    return True
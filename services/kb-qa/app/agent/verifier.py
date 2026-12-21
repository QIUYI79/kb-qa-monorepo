"""agent/verifier: 三档裁决 accept / retry / refuse。

不是打分器，是守门人 —— 只有三个动作。

★ 为什么必须同时收 citations 和 bad_citations：
   generate() 返回的 citations 是"已过滤的合法编号"，只拿它判断越界永远是 False，
   retry 分支会变成死代码。越界信息在 bad_citations 里。

★ 裁决优先级（重要）：
   空答案 → refuse（无内容可救）
   检索为空 → refuse（严格 RAG 策略下）
   引用越界 → retry（内容可能有价值，回灌修正）
   无引用 → 拒答? refuse : retry
   其余 → accept

   注意 refuse 判定必须晚于"是否有有效内容"的判断：
   模型说"资料中没有提及 X，但提到了 Y"并给出 Y 的合法引用时，
   这是部分可用答案，不该整体 refuse。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


# ---------- 拒答话术词表 ----------
# 强信号：语义上明确表示"答不了"，几乎不会出现在正常答案的论述中
REFUSE_PHRASES_STRONG = (
    "无法从给定资料回答",
    "无法根据资料回答",
    "无法根据给定资料回答",
    "知识库未包含",
    "资料中没有提及",
    "资料中未提及",
    "未找到相关信息",
    "检索结果为空",
)

# 弱信号：可能是拒答，也可能是正常论述的一部分，需配合长度约束
REFUSE_PHRASES_WEAK = (
    "没有相关信息",
    "无法回答",
    "没有找到",
)

# 纯拒答答案通常很短。超过此长度说明模型实际给了内容，
# 即使开头带拒答话术也不应判 refuse。
REFUSE_MAX_LEN = 200

# 前导噪音：markdown 标记、引号、括号、全角标点、全角空格
_LEADING_NOISE = re.compile(r'^[\s\*#>\-—~`"\'（(【「\[\u3000]+')
# 尾部噪音：与前导对称，用于归一化时清理结尾符号
_TRAILING_NOISE = re.compile(r'[\s\*#>\-—~`"\'）)】」\]\u3000]+$')
# 前导语气词/引导语 —— 复合长词必须排在短词前面
_LEADING_FILLER = re.compile(
    r'^(很抱歉|对不起|不好意思|很遗憾|抱歉'
    r'|根据检索结果|根据资料|根据知识库|经查询|经检索|经查|根据)'
    r'[，,。\s：:]*'
)
# 判断答案是否"只有符号没有实质内容"
_SUBSTANTIVE = re.compile(r'[\u4e00-\u9fa5a-zA-Z0-9]')


@dataclass
class Verdict:
    action: str                 # accept | retry | refuse
    reason: str
    # 可观测字段：用于离线统计拒答率/retry率/命中率，不参与裁决逻辑
    meta: dict = field(default_factory=dict)


def _normalize_head(answer: str) -> str:
    """剥离前导/尾部 markdown 符号与语气词，返回归一化后的答案开头（小写）。

    处理 "**抱歉，资料中没有提及" 这类叠加前缀，循环剥离直到稳定。
    """
    # 先去掉所有首尾空白（含全角空格 \u3000）
    s = answer.strip()

    # 循环剥离前导噪音和语气词，直到不再变化
    prev = None
    while prev != s:
        prev = s
        s = _LEADING_NOISE.sub('', s)
        s = _LEADING_FILLER.sub('', s)

    # 去掉尾部噪音（不影响 startswith，但让 head 更干净）
    s = _TRAILING_NOISE.sub('', s)

    return s.strip().lower()


def _is_empty_answer(answer: str) -> bool:
    """答案是否为空或无实质内容（只有标点/符号/空白）。"""
    if not answer:
        return True
    return _SUBSTANTIVE.search(answer) is None


def _detect_refuse(answer: str) -> bool:
    """判断答案是否明确表示拒答。

    规则：
      1. 归一化后以强拒答话术开头 → 拒答
      2. 归一化后以弱拒答话术开头 且 答案很短 → 拒答
      3. 其余情况不判拒答（避免答案中间出现关键词被误伤）
    """
    if _is_empty_answer(answer):
        return True

    head = _normalize_head(answer)
    if not head:
        return True

    for p in REFUSE_PHRASES_STRONG:
        if head.startswith(p):
            return True

    if len(answer) <= REFUSE_MAX_LEN:
        for p in REFUSE_PHRASES_WEAK:
            if head.startswith(p):
                return True

    return False


def verify(answer: str, citations: list[int], bad_citations: list[int],
           n_chunks: int, hits: int, *, strict_rag: bool = True) -> Verdict:
    """三档裁决。

    Args:
        answer:        模型生成的答案原文
        citations:     generate() 已过滤的合法引用编号
        bad_citations: generate() 检测到的越界引用编号
        n_chunks:      本次检索返回的 chunk 总数（引用编号约定为 1..n_chunks）
        hits:          检索命中数
        strict_rag:    严格 RAG 模式。True 时检索为空直接 refuse；
                       False 时允许模型基于参数化知识作答，继续走引用校验。

    Returns:
        Verdict(action, reason, meta)
    """
    meta = {"hits": hits, "n_chunks": n_chunks,
            "n_citations": len(citations), "n_bad": len(bad_citations)}

    # ---- 1. 空答案：无内容可救，直接 refuse ----
    if _is_empty_answer(answer):
        return Verdict("refuse", "答案为空", meta)

    # ---- 2. 检索为空 ----
    if hits == 0 and strict_rag:
        return Verdict("refuse", "检索无结果", meta)

    # ---- 3. 有内容就优先看内容质量，拒答判定放在引用校验之后 ----
    #        （模型可能说"资料中没有提及X"但同时给出了Y的有效引用）

    # 3a. 引用越界：内容可能有价值，回灌修正
    if bad_citations:
        meta["bad"] = sorted(set(bad_citations))
        return Verdict("retry", f"引用越界: {sorted(set(bad_citations))}", meta)

    # 3b. 完全无引用
    if not citations:
        # 无引用 + 明确拒答 → 模型自认答不了，retry 也没意义
        if _detect_refuse(answer):
            return Verdict("refuse", "模型判定资料不足", meta)
        # 无引用但有实质内容 → 回灌要求补引用
        return Verdict("retry", "答案未标注引用", meta)

    # 3c. 双保险：调用方传了未过滤的 citations 也不放行
    valid = set(range(1, n_chunks + 1))
    invalid = set(citations) - valid
    if invalid:
        meta["bad"] = sorted(invalid)
        return Verdict("retry", f"引用越界: {sorted(invalid)}", meta)

    # ---- 4. 引用合法且非空 → accept ----
    #      即使答案里提到"资料中没有提及X"，只要给出了合法引用的实质内容，
    #      就是部分可用答案，accept 比 refuse 更合理。
    return Verdict("accept", "引用合法", meta)
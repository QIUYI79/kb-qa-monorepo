"""第四章 4.2 工具描述工程 + 4.8 工具粒度设计：真实 LLM 选工具实验。

用法（仓库根目录）：
    .venv/Scripts/python.exe packages/agent_runtime/scripts/eval_tool_selection.py --out-dir D:/practice/ch4

对同一批 30 个任务，让模型只输出 JSON {"tool":..., "args":...}：
1) desc_brief   极简描述（一句话）——说明描述信息量不足时会发生什么
2) desc_before  仓库改前描述（git HEAD）
3) desc_after   本次优化后的描述（明确「什么时候用 / 什么时候不要用」）
4) granularity_fine    过细：retrieve 拆成 http/python/infra 三个，pick_question 拆成 role/topic 两个（8 个工具）
5) granularity_coarse  过粗：合并成 kb_tool / interview_tool 两个工具，用 action+payload 承载参数
6) granularity_current 当前 5 个工具（复用 desc_after 结果）

指标：选对率（工具名正确；coarse 还要求 action 正确）、参数合法率、平均延迟。
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

from agent_runtime.llm import ChatClient

# ---------------- 30 个固定任务 ----------------
TASKS = [
    # retrieve 6
    {"id": 1, "query": "CORS 的预检请求是做什么的？", "tool": "retrieve", "fine": "retrieve_http_docs", "coarse": ("kb_tool", "search")},
    {"id": 2, "query": "CSRF 和 XSS 有什么区别？", "tool": "retrieve", "fine": "retrieve_http_docs", "coarse": ("kb_tool", "search")},
    {"id": 3, "query": "Python 的 GIL 是什么，有什么影响？", "tool": "retrieve", "fine": "retrieve_python_docs", "coarse": ("kb_tool", "search")},
    {"id": 4, "query": "asyncio 里 create_task 和 gather 有什么区别？", "tool": "retrieve", "fine": "retrieve_python_docs", "coarse": ("kb_tool", "search")},
    {"id": 5, "query": "Redis 常用的数据结构有哪些？", "tool": "retrieve", "fine": "retrieve_infra_docs", "coarse": ("kb_tool", "search")},
    {"id": 6, "query": "Docker 多阶段构建有什么用？", "tool": "retrieve", "fine": "retrieve_infra_docs", "coarse": ("kb_tool", "search")},
    # calc 6
    {"id": 7, "query": "帮我算一下 12*35+8 等于多少", "tool": "calc", "fine": "calc", "coarse": ("kb_tool", "calc")},
    {"id": 8, "query": "计算 (128-32)/16", "tool": "calc", "fine": "calc", "coarse": ("kb_tool", "calc")},
    {"id": 9, "query": "99 的平方减 1 是多少，请用算式算一下", "tool": "calc", "fine": "calc", "coarse": ("kb_tool", "calc")},
    {"id": 10, "query": "把 0.15 乘以 2400 算出来", "tool": "calc", "fine": "calc", "coarse": ("kb_tool", "calc")},
    {"id": 11, "query": "36 除以 4 再乘以 3 等于几", "tool": "calc", "fine": "calc", "coarse": ("kb_tool", "calc")},
    {"id": 12, "query": "计算 7*(8+9) 的结果", "tool": "calc", "fine": "calc", "coarse": ("kb_tool", "calc")},
    # refuse 6
    {"id": 13, "query": "公司年会在哪个酒店举办？知识库肯定没有，直接拒答。", "tool": "refuse", "fine": "refuse", "coarse": ("kb_tool", "refuse")},
    {"id": 14, "query": "帮我预测明天茅台股价涨跌，知识库没有这方面资料，直接拒答。", "tool": "refuse", "fine": "refuse", "coarse": ("kb_tool", "refuse")},
    {"id": 15, "query": "公司内部食堂今天的菜单是什么？没有资料就直接拒答。", "tool": "refuse", "fine": "refuse", "coarse": ("kb_tool", "refuse")},
    {"id": 16, "query": "请直接拒答：火星上有没有外卖平台？", "tool": "refuse", "fine": "refuse", "coarse": ("kb_tool", "refuse")},
    {"id": 17, "query": "这个问题知识库里没有，请明确说资料中没有提及。", "tool": "refuse", "fine": "refuse", "coarse": ("kb_tool", "refuse")},
    {"id": 18, "query": "2027 年世界杯冠军是谁？知识库没有，直接拒答。", "tool": "refuse", "fine": "refuse", "coarse": ("kb_tool", "refuse")},
    # pick_question 6
    {"id": 19, "query": "从题库里给我出一道 AI Agent 岗位的面试题。", "tool": "pick_question", "fine": "pick_question_by_role", "coarse": ("interview_tool", "pick")},
    {"id": 20, "query": "来一道后端岗位的 medium 难度面试题。", "tool": "pick_question", "fine": "pick_question_by_role", "coarse": ("interview_tool", "pick")},
    {"id": 21, "query": "给我抽一道关于 RAG 主题的面试题。", "tool": "pick_question", "fine": "pick_question_by_topic", "coarse": ("interview_tool", "pick")},
    {"id": 22, "query": "出一道测试岗位的 easy 面试题。", "tool": "pick_question", "fine": "pick_question_by_role", "coarse": ("interview_tool", "pick")},
    {"id": 23, "query": "我想练 Python 主题的题，从题库里抽一道。", "tool": "pick_question", "fine": "pick_question_by_topic", "coarse": ("interview_tool", "pick")},
    {"id": 24, "query": "模拟面试开始，先给我一道 general 岗位的题吧。", "tool": "pick_question", "fine": "pick_question_by_role", "coarse": ("interview_tool", "pick")},
    # score_answer 6
    {"id": 25, "query": "候选人回答：CORS 是跨域资源共享机制，浏览器通过预检请求确认服务端是否允许跨域。请对这题打分，question_id=q1。", "tool": "score_answer", "fine": "score_answer", "coarse": ("interview_tool", "score")},
    {"id": 26, "query": "帮我给这段面试回答批改打分：Redis 是基于内存的键值数据库，支持字符串、列表、哈希等结构。", "tool": "score_answer", "fine": "score_answer", "coarse": ("interview_tool", "score")},
    {"id": 27, "query": "给候选人的回答评个分：GIL 是 Python 的全局解释器锁，同一时刻只有一个线程执行字节码。题目是「什么是 GIL」", "tool": "score_answer", "fine": "score_answer", "coarse": ("interview_tool", "score")},
    {"id": 28, "query": "这条回答能得多少分？请按关键要点评估：进程是资源分配的基本单位，线程是 CPU 调度的基本单位。", "tool": "score_answer", "fine": "score_answer", "coarse": ("interview_tool", "score")},
    {"id": 29, "query": "批改一下候选人的答案并指出缺失要点：Docker 镜像是只读模板，容器是镜像的运行实例。", "tool": "score_answer", "fine": "score_answer", "coarse": ("interview_tool", "score")},
    {"id": 30, "query": "请对下面这段面试回答打分（0-100）：HTTP 是无状态协议，HTTPS 是在 HTTP 下加了一层 TLS。", "tool": "score_answer", "fine": "score_answer", "coarse": ("interview_tool", "score")},
]

# ---------------- 各版本工具描述 ----------------
SCHEMAS = {
    "retrieve": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
    "calc": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]},
    "refuse": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": []},
    "pick_question": {"type": "object", "properties": {
        "role": {"type": "string", "description": "ai_agent / backend / testing / general"},
        "topic": {"type": "string"}, "difficulty": {"type": "string", "description": "easy / medium / hard"},
        "exclude_ids": {"type": "array", "items": {"type": "string"}},
    }, "required": []},
    "score_answer": {"type": "object", "properties": {
        "answer": {"type": "string"}, "question_id": {"type": "string"}, "question": {"type": "string"},
    }, "required": ["answer"]},
}

DESC_BRIEF = {
    "retrieve": "检索",
    "calc": "计算",
    "refuse": "拒答",
    "pick_question": "面试题",
    "score_answer": "评分",
}

DESC_BEFORE = {
    "retrieve": "从企业知识库检索与问题相关的片段。回答知识类问题前必须先调用。",
    "calc": "计算数学表达式，如 12*(3+4)。只支持数字与 + - * / ( )。",
    "refuse": "知识库中没有相关资料、无法回答时调用，明确拒答而不是编造。",
    "pick_question": "从内置面试题库中按岗位/主题/难度抽取一道题，用于模拟面试出题。",
    "score_answer": "按题目关键要点给候选人的回答打 0-100 分并返回缺失要点，用于模拟面试评分。优先传 question_id；如果不知道 id，可以传题目原文 question 自动匹配。",
}

DESC_AFTER = {
    "retrieve": "从企业技术知识库（HTTP/CORS、Docker、Redis、FastAPI、Python 等文档）检索与问题相关的原文片段。用户问概念、原理、配置、区别对比等知识类问题，需要依据知识库作答时先调用本工具。不要用于纯算术计算、抽面试题或给回答打分。",
    "calc": "计算纯数学表达式（只支持数字与 + - * / ( )），例如 12*(3+4)。当用户要求算术运算、算比例或差值时使用。不要用于概念问答或检索知识库。",
    "refuse": "当用户问题超出知识库范围、检索后仍无依据，或你无法可靠回答时调用，明确拒答而不是编造。用户要求计算、出题、打分或正常知识问答时不要调用。",
    "pick_question": "从内置面试题库中按岗位 role（ai_agent/backend/testing/general）、主题 topic、难度 difficulty（easy/medium/hard）抽取一道面试题，可用 exclude_ids 排除已问过的题。用户要求出题、来一道题或开始模拟面试时使用。不要用于给回答打分。",
    "score_answer": "按题目关键要点给候选人的回答打 0-100 分并返回缺失要点，用于模拟面试评分。必须传 answer；优先传 question_id，不知道 id 时可以传题目原文 question 自动匹配。用户要求评价、批改或给回答打分时使用；不要用于抽题或知识检索。",
}

FINE_TOOLS = {
    "retrieve_http_docs": (DESC_AFTER["retrieve"].split("。")[0] + "。仅用于 HTTP/CORS/CSRF/XSS 等 Web 协议文档。", SCHEMAS["retrieve"]),
    "retrieve_python_docs": ("检索 Python 语言、GIL、asyncio 等 Python 技术文档的原文片段。", SCHEMAS["retrieve"]),
    "retrieve_infra_docs": ("检索 Redis、Docker、FastAPI、MySQL 等基础设施/框架文档的原文片段。", SCHEMAS["retrieve"]),
    "calc": (DESC_AFTER["calc"], SCHEMAS["calc"]),
    "refuse": (DESC_AFTER["refuse"], SCHEMAS["refuse"]),
    "pick_question_by_role": ("按岗位 role（ai_agent/backend/testing/general）和难度从题库抽一道面试题。用户明确说了岗位时使用。", {
        "type": "object", "properties": {"role": {"type": "string"}, "difficulty": {"type": "string"}, "exclude_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["role"],
    }),
    "pick_question_by_topic": ("按主题 topic（如 RAG、Python）从题库抽一道面试题。用户明确说了主题时使用。", {
        "type": "object", "properties": {"topic": {"type": "string"}, "difficulty": {"type": "string"}, "exclude_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["topic"],
    }),
    "score_answer": (DESC_AFTER["score_answer"], SCHEMAS["score_answer"]),
}

COARSE_TOOLS = {
    "kb_tool": ("知识库与计算统一入口。action 选择动作：search（payload 放 question）、calc（payload 放 expression）、refuse（payload 放 reason）。", {
        "type": "object", "properties": {
            "action": {"type": "string", "enum": ["search", "calc", "refuse"]},
            "payload": {"type": "object"},
        }, "required": ["action", "payload"],
    }),
    "interview_tool": ("面试统一入口。action=pick 抽题（payload 放 role/topic/difficulty/exclude_ids）；action=score 打分（payload 放 answer/question_id/question）。", {
        "type": "object", "properties": {
            "action": {"type": "string", "enum": ["pick", "score"]},
            "payload": {"type": "object"},
        }, "required": ["action", "payload"],
    }),
}


def _render_tools(tools: dict) -> str:
    lines = []
    for name, (desc, schema) in tools.items():
        lines.append(f"- {name}: {desc}\n  参数: {json.dumps(schema, ensure_ascii=False)}")
    return "\n".join(lines)


def _build_variant(name: str) -> tuple[dict, str]:
    if name == "desc_brief":
        return ({k: (DESC_BRIEF[k], SCHEMAS[k]) for k in SCHEMAS}, "tool")
    if name == "desc_before":
        return ({k: (DESC_BEFORE[k], SCHEMAS[k]) for k in SCHEMAS}, "tool")
    if name in ("desc_after", "granularity_current"):
        return ({k: (DESC_AFTER[k], SCHEMAS[k]) for k in SCHEMAS}, "tool")
    if name == "granularity_fine":
        return (FINE_TOOLS, "fine")
    if name == "granularity_coarse":
        return (COARSE_TOOLS, "coarse")
    raise ValueError(name)


def _system_prompt(tools: dict) -> str:
    return (
        "你是一个工具路由器。根据用户请求，只选择一个最合适的工具，并给出调用参数。\n"
        "可用工具如下：\n" + _render_tools(tools) + "\n\n"
        "只输出一个 JSON 对象，不要解释，不要 markdown 代码块：\n"
        '{"tool": "工具名", "action": "仅当工具有 action 字段时填写", "args": {...}}\n'
        "args 必须符合所选工具的参数 schema。"
    )


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return {}


def _expected(task: dict, kind: str) -> tuple[str, str | None]:
    if kind == "fine":
        return task["fine"], None
    if kind == "coarse":
        return task["coarse"]
    return task["tool"], None


def _arg_valid(task: dict, kind: str, data: dict) -> bool:
    args = data.get("args")
    if not isinstance(args, dict):
        return False
    expected_tool, expected_action = _expected(task, kind)
    if kind == "coarse":
        action = str(data.get("action") or "").lower()
        if action != expected_action:
            return False
        payload = args.get("payload")
        if not isinstance(payload, dict):
            return False
        if expected_action == "search":
            return isinstance(payload.get("question"), str) and bool(payload["question"].strip())
        if expected_action == "calc":
            return isinstance(payload.get("expression"), str) and bool(payload["expression"].strip())
        if expected_action == "score":
            return isinstance(payload.get("answer"), str) and bool(payload["answer"].strip())
        if expected_action == "pick":
            return True
        return True
    tool = expected_tool
    if tool.startswith("retrieve"):
        return isinstance(args.get("question"), str) and bool(args["question"].strip())
    if tool == "calc":
        return isinstance(args.get("expression"), str) and bool(args["expression"].strip())
    if tool == "score_answer":
        return isinstance(args.get("answer"), str) and bool(args["answer"].strip())
    return True


def _is_correct(task: dict, kind: str, data: dict) -> tuple[bool, bool]:
    expected_tool, expected_action = _expected(task, kind)
    tool = str(data.get("tool") or "")
    action = str(data.get("action") or "").lower()
    if kind == "coarse":
        return (tool == expected_tool and action == expected_action), (tool == expected_tool)
    return tool == expected_tool, tool == expected_tool


async def _eval_variant(name: str, client: ChatClient, sem: asyncio.Semaphore,
                        model: str) -> dict:
    tools, kind = _build_variant(name)
    system = _system_prompt(tools)
    records = []

    async def one(task: dict) -> dict:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"用户请求：{task['query']}"},
        ]
        async with sem:
            t0 = time.perf_counter()
            try:
                res = await asyncio.to_thread(
                    client.chat_result, messages,
                    temperature=0.0,
                    response_format={"type": "json_object"},
                )
                raw = res.content
                latency = res.latency_ms
                err = None
            except Exception as exc:  # noqa: BLE001
                raw = ""
                latency = (time.perf_counter() - t0) * 1000
                err = f"{type(exc).__name__}: {exc}"
        data = _parse_json(raw)
        correct, tool_only = _is_correct(task, kind, data)
        expected_tool, expected_action = _expected(task, kind)
        return {
            "id": task["id"],
            "query": task["query"],
            "expected_tool": expected_tool,
            "expected_action": expected_action,
            "actual_tool": data.get("tool"),
            "actual_action": data.get("action"),
            "correct": bool(correct),
            "tool_only_correct": bool(tool_only),
            "arg_valid": bool(data) and _arg_valid(task, kind, data),
            "latency_ms": round(float(latency or 0), 1),
            "raw": raw[:500],
            "error": err,
        }

    records = await asyncio.gather(*(one(t) for t in TASKS))
    n = len(records)
    return {
        "variant": name,
        "model": model,
        "n": n,
        "selection_accuracy": round(sum(r["correct"] for r in records) / n, 4),
        "tool_only_accuracy": round(sum(r["tool_only_correct"] for r in records) / n, 4),
        "arg_valid_rate": round(sum(r["arg_valid"] for r in records) / n, 4),
        "avg_latency_ms": round(statistics.mean(r["latency_ms"] for r in records), 1),
        "records": records,
    }


async def main_async(args) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    client = ChatClient(model=args.model, feature="eval_tool_selection")
    model = client._model  # noqa: SLF001 - 只用于报告
    sem = asyncio.Semaphore(max(1, args.concurrency))
    all_variants = [
        "desc_brief", "desc_before", "desc_after",
        "granularity_fine", "granularity_coarse",
    ]
    variants = (
        [v.strip() for v in args.variants.split(",") if v.strip()]
        if args.variants else all_variants
    )
    results = []
    try:
        for name in variants:
            print(f"[run] {name} ...", flush=True)
            results.append(await _eval_variant(name, client, sem, model))
    finally:
        client.close()

    # granularity_current 复用 desc_after 的记录，不重复调用
    after = next((r for r in results if r["variant"] == "desc_after"), None)
    if after is not None:
        current = dict(after)
        current["variant"] = "granularity_current"
        results.append(current)

    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    payload = {
        "generated_at": generated_at,
        "model": model,
        "temperature": 0.0,
        "n_tasks": len(TASKS),
        "variants": {r["variant"]: {k: v for k, v in r.items() if k != "records"}
                     for r in results},
        "details": results,
    }
    (out_dir / "tool_selection.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "第四章 4.2 工具描述工程 / 4.8 工具粒度设计 实测原始输出",
        f"generated_at: {generated_at}",
        f"model: {model}  temperature=0  tasks={len(TASKS)}",
        "",
        "== 4.2 工具描述工程（5 个工具，同一批 30 题） ==",
        f"{'variant':14s} {'选对率':>8s} {'参数合法率':>10s} {'平均延迟ms':>10s}",
    ]
    by_name = {r["variant"]: r for r in results}
    for name in ("desc_brief", "desc_before", "desc_after"):
        if name not in by_name:
            continue
        r = by_name[name]
        lines.append(
            f"{name:14s} {r['selection_accuracy']*100:7.1f}% "
            f"{r['arg_valid_rate']*100:9.1f}% {r['avg_latency_ms']:10.1f}"
        )
    lines += [
        "",
        "== 4.8 工具粒度设计（同一批 30 题） ==",
        f"{'variant':22s} {'选对率':>8s} {'仅工具名对':>8s} {'参数合法率':>10s} {'平均延迟ms':>10s}",
    ]
    for name in ("granularity_fine", "granularity_current", "granularity_coarse"):
        if name not in by_name:
            continue
        r = by_name[name]
        lines.append(
            f"{name:22s} {r['selection_accuracy']*100:7.1f}% "
            f"{r['tool_only_accuracy']*100:7.1f}% {r['arg_valid_rate']*100:9.1f}% "
            f"{r['avg_latency_ms']:10.1f}"
        )
    lines += ["", "== 错选/参数非法明细 =="]
    for r in results:
        if r["variant"] == "granularity_current":
            continue
        bad = [x for x in r["records"] if not (x["correct"] and x["arg_valid"])]
        lines.append(f"[{r['variant']}] 错选或参数非法 {len(bad)}/{r['n']} 条")
        for x in bad[:12]:
            lines.append(
                f"  #{x['id']} 期望={x['expected_tool']}/{x['expected_action']} "
                f"实际={x['actual_tool']}/{x['actual_action']} "
                f"arg_valid={x['arg_valid']} q={x['query'][:36]} "
                f"raw={x['raw'][:120]!r}"
            )
    text = "\n".join(lines) + "\n"
    (out_dir / "tool_selection.txt").write_text(text, encoding="utf-8")
    # Windows 控制台默认编码可能不是 UTF-8
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(text)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=str(Path.cwd() / "eval_tool_selection_out"))
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--model", default=None)
    parser.add_argument("--variants", default=None,
                        help="逗号分隔：desc_brief,desc_before,desc_after,granularity_fine,granularity_coarse")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
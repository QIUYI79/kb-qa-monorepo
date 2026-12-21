"""agent/tools: 3 个工具（retrieve / calc / refuse）。

★ 关键：tenant 由闭包注入，工具 schema 里没有 tenant 参数 ——
  模型看不到、也传不进租户，越权在结构上不可能发生。
"""
import ast
import asyncio
import operator

from app.agent.runtime import Tool

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST):
    """安全求值：只认数字常量 + 四则运算 + 正负号，不执行任何代码。

    不用 eval()：字符白名单是字符串层的过滤，绕法一多就不敢担保；
    走 AST 是结构层限制 —— 没写进白名单的节点类型一律拒绝。
    """
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if type(node.value) not in (int, float):     # bool 是 int 子类，必须用 type 判
            raise ValueError("只支持数字常量")
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Div) and right == 0:
            raise ValueError("除数不能为 0")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError(f"不支持的语法: {type(node).__name__}")


def merge_numbered_hits(hits: list[dict], pool: list[dict]) -> list[dict]:
    """Merge hits into a request-global citation pool and return numbered hits."""
    seen = {h["chunk_id"]: i for i, h in enumerate(pool, start=1)}
    out = []
    for h in hits:
        cid = h["chunk_id"]
        if cid not in seen:
            pool.append({"chunk_id": cid, "score": float(h["score"])})
            seen[cid] = len(pool)
        out.append({"n": seen[cid], "chunk_id": cid,
                    "text": h["text"][:300],
                    "score": round(h["score"], 4)})
    return out


def make_retrieve_tool(store, embedder, tenant_id: str, top_k: int = 3,
                       collected: list[dict] | None = None) -> Tool:
    """collected 是跨多次 retrieve 调用的全局编号池。

    ★ 模型可能多次调 retrieve；如果每次编号都从 1 开始，最终答案里的 [1]
      指哪一次调用说不清，citations / 命中率都算不对。池子按 chunk_id 去重，
      编号只增不减，模型引用的一直是全局编号 n。
    """
    pool: list[dict] = collected if collected is not None else []

    async def _run(question: str) -> dict:
        if not question or not question.strip():
            raise ValueError("question 不能为空")

        def _sync_query():
            qv = embedder.embed(question)
            return store.query(tenant_id, qv, top_k=top_k)   # ← 闭包里的 tenant

        # 同步的 embed/query 放线程池：否则阻塞事件循环，wait_for 也切不断
        hits = await asyncio.to_thread(_sync_query)
        out = merge_numbered_hits(hits, pool)
        return {"hits": out, "note": "引用时用 n 作为编号"}

    return Tool(
        name="retrieve",
        description="从企业知识库检索与问题相关的片段。回答知识类问题前必须先调用。",
        schema={"type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"]},
        fn=_run,
    )


def make_calc_tool() -> Tool:
    async def _run(expression: str) -> dict:
        if not expression or len(expression) > 200:
            raise ValueError("表达式为空或过长（上限 200 字符）")
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError:
            raise ValueError("表达式语法错误，只支持数字与 + - * / ( )")
        return {"result": _eval_node(tree)}

    return Tool(
        name="calc",
        description="计算数学表达式，如 12*(3+4)。只支持数字与 + - * / ( )。",
        schema={"type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"]},
        fn=_run,
    )


def make_refuse_tool() -> Tool:
    async def _run(reason: str = "") -> dict:
        return {"refused": True, "reason": reason}

    return Tool(
        name="refuse",
        description="知识库中没有相关资料、无法回答时调用，明确拒答而不是编造。",
        schema={"type": "object",
                "properties": {"reason": {"type": "string"}},
                "required": []},
        fn=_run,
    )
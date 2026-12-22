"""Model-facing tools. Retrieval crosses HTTP; calc/refuse are local."""
import ast
import operator

from pydantic import BaseModel, Field

from .kbqa_client import KbqaClient
from .runtime import Tool


class RetrieveArgs(BaseModel):
    question: str = Field(min_length=1, description="要在知识库检索的问题")


class CalcArgs(BaseModel):
    expression: str = Field(
        min_length=1,
        max_length=200,
        description="数学表达式，只支持数字与 + - * / ( )",
    )


class RefuseArgs(BaseModel):
    reason: str = Field(default="", description="拒答的理由")


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if type(node.value) not in (int, float):
            raise ValueError("只支持数字常量")
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Div) and right == 0:
            raise ValueError("除数不能为 0")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _eval_node(node.operand)
    raise ValueError(f"不支持的语法: {type(node).__name__}")


def merge_numbered_hits(hits: list[dict], pool: list[dict]) -> list[dict]:
    """Merge hits into a request-global citation pool and return numbered hits."""
    seen = {h["chunk_id"]: i for i, h in enumerate(pool, start=1)}
    out = []
    for hit in hits:
        chunk_id = hit["chunk_id"]
        if chunk_id not in seen:
            pool.append({"chunk_id": chunk_id, "score": float(hit["score"])})
            seen[chunk_id] = len(pool)
        out.append({
            "n": seen[chunk_id],
            "chunk_id": chunk_id,
            "text": hit["text"][:300],
            "score": round(float(hit["score"]), 4),
        })
    return out


def make_retrieve_tool(
    client: KbqaClient,
    top_k: int = 3,
    collected: list[dict] | None = None,
) -> Tool:
    """Build a retrieve tool that calls kb-qa over HTTP.

    The tool schema exposes only ``question``. JWT and tenant remain inside
    kb-qa; the model can neither see nor override them.
    """
    pool: list[dict] = collected if collected is not None else []

    async def _run(question: str) -> dict:
        payload = await client.retrieve(question, top_k=top_k)
        return {
            "hits": merge_numbered_hits(payload.get("hits", []), pool),
            "note": "引用时用 n 作为编号",
        }

    return Tool(
        name="retrieve",
        description="从企业知识库检索与问题相关的片段。回答知识类问题前必须先调用。",
        schema={
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
        },
        fn=_run,
        args_model=RetrieveArgs,
    )


def make_calc_tool() -> Tool:
    async def _run(expression: str) -> dict:
        if not expression or len(expression) > 200:
            raise ValueError("表达式为空或过长（上限 200 字符）")
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError as exc:
            raise ValueError("表达式语法错误，只支持数字与 + - * / ( )") from exc
        return {"result": _eval_node(tree)}

    return Tool(
        name="calc",
        description="计算数学表达式，如 12*(3+4)。只支持数字与 + - * / ( )。",
        schema={
            "type": "object",
            "properties": {"expression": {"type": "string"}},
            "required": ["expression"],
        },
        fn=_run,
        args_model=CalcArgs,
    )


def make_refuse_tool() -> Tool:
    async def _run(reason: str = "") -> dict:
        return {"refused": True, "reason": reason}

    return Tool(
        name="refuse",
        description="知识库中没有相关资料、无法回答时调用，明确拒答而不是编造。",
        schema={
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": [],
        },
        fn=_run,
        args_model=RefuseArgs,
    )
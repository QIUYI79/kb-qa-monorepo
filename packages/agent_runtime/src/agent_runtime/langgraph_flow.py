"""4.6 状态管理（LangGraph）：把 RAG 问答编排成一张状态图。

状态图（Mermaid）：
    stateDiagram-v2
        [*] --> route
        route --> retrieve: 问题非空
        route --> fallback: 问题为空
        retrieve --> grade: 检索成功
        retrieve --> fallback: 检索异常
        grade --> generate: 证据足够
        grade --> rewrite: 证据不足且 attempt < max_attempts
        grade --> refuse: 证据不足且 attempt >= max_attempts
        rewrite --> retrieve: attempt += 1
        generate --> verify: 生成成功
        generate --> fallback: 生成异常
        verify --> accept: verdict=accept
        verify --> rewrite: verdict=retry 且 attempt < max_attempts
        verify --> refuse: verdict=refuse 或重试耗尽
        accept --> [*]
        refuse --> [*]
        fallback --> [*]

每个节点的退出条件：
- route：问题为空 → fallback；否则 → retrieve
- retrieve：异常 → fallback；正常 → grade
- grade：足够 → generate；不足且还有重试额度 → rewrite；额度耗尽 → refuse
- generate：异常 → fallback；正常 → verify
- verify：accept → accept；retry 且还有额度 → rewrite；否则 → refuse
- rewrite：attempt+1 后回到 retrieve（唯一的循环边）
"""
import operator
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph


class RAGState(TypedDict, total=False):
    question: str
    query: str
    attempt: int
    max_attempts: int
    hits: list[Any]
    sufficient: bool
    answer: str
    verdict: str
    status: str
    error: str
    trace: Annotated[list[str], operator.add]


def build_rag_graph(
    *,
    retrieve_fn: Callable[[str], list[Any]],
    grade_fn: Callable[[str, list[Any]], bool],
    generate_fn: Callable[[str, list[Any]], str],
    verify_fn: Callable[[str, list[Any]], str],
    rewrite_fn: Callable[[str, int], str] | None = None,
):
    """编译 LangGraph 状态图；所有依赖注入，测试不调网络。"""

    def route(state: RAGState) -> RAGState:
        return {
            "query": state.get("query") or state.get("question", ""),
            "attempt": int(state.get("attempt", 0)),
            "max_attempts": int(state.get("max_attempts", 2)),
            "trace": ["route"],
        }

    def retrieve(state: RAGState) -> RAGState:
        try:
            hits = list(retrieve_fn(state.get("query") or state.get("question", "")) or [])
            return {"hits": hits, "trace": ["retrieve"]}
        except Exception as exc:  # noqa: BLE001 - 状态图统一走 fallback
            return {"error": f"retrieve: {exc}", "trace": ["retrieve:error"]}

    def grade(state: RAGState) -> RAGState:
        sufficient = bool(grade_fn(state.get("question", ""), list(state.get("hits") or [])))
        return {"sufficient": sufficient, "trace": [f"grade:{sufficient}"]}

    def rewrite(state: RAGState) -> RAGState:
        attempt = int(state.get("attempt", 0)) + 1
        question = state.get("question", "")
        new_query = (
            rewrite_fn(question, attempt) if rewrite_fn is not None else question
        )
        return {"query": new_query, "attempt": attempt, "trace": ["rewrite"]}

    def generate(state: RAGState) -> RAGState:
        try:
            answer = str(generate_fn(
                state.get("question", ""), list(state.get("hits") or [])
            ) or "")
            return {"answer": answer, "trace": ["generate"]}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"generate: {exc}", "trace": ["generate:error"]}

    def verify(state: RAGState) -> RAGState:
        verdict = str(verify_fn(
            state.get("answer", ""), list(state.get("hits") or [])
        ) or "refuse").lower()
        if verdict not in ("accept", "retry", "refuse"):
            verdict = "refuse"
        return {"verdict": verdict, "trace": [f"verify:{verdict}"]}

    def accept(state: RAGState) -> RAGState:
        return {"status": "accepted", "trace": ["accept"]}

    def refuse(state: RAGState) -> RAGState:
        return {"status": "refused", "trace": ["refuse"]}

    def fallback(state: RAGState) -> RAGState:
        return {"status": "failed", "trace": ["fallback"]}

    def _after_route(state: RAGState) -> str:
        return "retrieve" if (state.get("question") or "").strip() else "fallback"

    def _after_retrieve(state: RAGState) -> str:
        return "fallback" if state.get("error") else "grade"

    def _after_grade(state: RAGState) -> str:
        if state.get("sufficient"):
            return "generate"
        if int(state.get("attempt", 0)) < int(state.get("max_attempts", 2)):
            return "rewrite"
        return "refuse"

    def _after_generate(state: RAGState) -> str:
        return "fallback" if state.get("error") else "verify"

    def _after_verify(state: RAGState) -> str:
        verdict = state.get("verdict", "refuse")
        if verdict == "accept":
            return "accept"
        if (verdict == "retry"
                and int(state.get("attempt", 0)) < int(state.get("max_attempts", 2))):
            return "rewrite"
        return "refuse"

    builder = StateGraph(RAGState)
    builder.add_node("route", route)
    builder.add_node("retrieve", retrieve)
    builder.add_node("grade", grade)
    builder.add_node("rewrite", rewrite)
    builder.add_node("generate", generate)
    builder.add_node("verify", verify)
    builder.add_node("accept", accept)
    builder.add_node("refuse", refuse)
    builder.add_node("fallback", fallback)

    builder.add_edge(START, "route")
    builder.add_conditional_edges("route", _after_route, {
        "retrieve": "retrieve", "fallback": "fallback",
    })
    builder.add_conditional_edges("retrieve", _after_retrieve, {
        "grade": "grade", "fallback": "fallback",
    })
    builder.add_conditional_edges("grade", _after_grade, {
        "generate": "generate", "rewrite": "rewrite", "refuse": "refuse",
    })
    builder.add_edge("rewrite", "retrieve")
    builder.add_conditional_edges("generate", _after_generate, {
        "verify": "verify", "fallback": "fallback",
    })
    builder.add_conditional_edges("verify", _after_verify, {
        "accept": "accept", "rewrite": "rewrite", "refuse": "refuse",
    })
    builder.add_edge("accept", END)
    builder.add_edge("refuse", END)
    builder.add_edge("fallback", END)
    return builder.compile()


def run_rag_graph(graph, question: str, *, max_attempts: int = 2) -> RAGState:
    return graph.invoke({
        "question": question,
        "attempt": 0,
        "max_attempts": max_attempts,
        "trace": [],
    })
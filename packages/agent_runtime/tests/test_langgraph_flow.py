from agent_runtime.langgraph_flow import build_rag_graph, run_rag_graph


def test_rag_graph_accept_path():
    calls = {"retrieve": 0, "generate": 0}

    def retrieve(q):
        calls["retrieve"] += 1
        return [{"chunk_id": "c1", "text": "CORS 是跨域资源共享"}]

    def generate(q, hits):
        calls["generate"] += 1
        return "CORS 是跨域资源共享。[1]"

    graph = build_rag_graph(
        retrieve_fn=retrieve,
        grade_fn=lambda q, hits: True,
        generate_fn=generate,
        verify_fn=lambda a, hits: "accept",
    )
    out = run_rag_graph(graph, "CORS 是什么")
    assert out["status"] == "accepted"
    assert out["answer"] == "CORS 是跨域资源共享。[1]"
    assert calls == {"retrieve": 1, "generate": 1}
    assert out["trace"] == [
        "route", "retrieve", "grade:True", "generate", "verify:accept", "accept",
    ]


def test_rag_graph_loops_with_rewrite_until_max_attempts_then_refuses():
    queries = []

    def retrieve(q):
        queries.append(q)
        return [{"chunk_id": "c1", "text": "无关"}]

    graph = build_rag_graph(
        retrieve_fn=retrieve,
        grade_fn=lambda q, hits: False,
        generate_fn=lambda q, hits: "should not run",
        verify_fn=lambda a, hits: "accept",
        rewrite_fn=lambda q, attempt: f"{q}#改写{attempt}",
    )
    out = run_rag_graph(graph, "原始问题", max_attempts=2)
    assert out["status"] == "refused"
    assert out["attempt"] == 2
    assert queries == ["原始问题", "原始问题#改写1", "原始问题#改写2"]
    assert out["trace"].count("rewrite") == 2
    assert "refuse" in out["trace"]


def test_rag_graph_verify_retry_reuses_rewrite_loop():
    queries = []

    def retrieve(q):
        queries.append(q)
        return [{"chunk_id": "c1", "text": "x"}]

    verdicts = iter(["retry", "accept"])

    graph = build_rag_graph(
        retrieve_fn=retrieve,
        grade_fn=lambda q, hits: True,
        generate_fn=lambda q, hits: "答案 [1]",
        verify_fn=lambda a, hits: next(verdicts),
        rewrite_fn=lambda q, attempt: f"{q} v{attempt}",
    )
    out = run_rag_graph(graph, "q", max_attempts=2)
    assert out["status"] == "accepted"
    assert out["attempt"] == 1
    assert queries == ["q", "q v1"]


def test_rag_graph_empty_question_routes_to_fallback():
    graph = build_rag_graph(
        retrieve_fn=lambda q: [],
        grade_fn=lambda q, hits: True,
        generate_fn=lambda q, hits: "x",
        verify_fn=lambda a, hits: "accept",
    )
    out = run_rag_graph(graph, "   ")
    assert out["status"] == "failed"
    assert out["trace"] == ["route", "fallback"]


def test_rag_graph_retrieve_exception_routes_to_fallback():
    def boom(q):
        raise RuntimeError("kb down")

    graph = build_rag_graph(
        retrieve_fn=boom,
        grade_fn=lambda q, hits: True,
        generate_fn=lambda q, hits: "x",
        verify_fn=lambda a, hits: "accept",
    )
    out = run_rag_graph(graph, "CORS")
    assert out["status"] == "failed"
    assert "retrieve: kb down" in out["error"]
    assert out["trace"] == ["route", "retrieve:error", "fallback"]


def test_rag_graph_generate_exception_routes_to_fallback():
    graph = build_rag_graph(
        retrieve_fn=lambda q: [{"chunk_id": "c1"}],
        grade_fn=lambda q, hits: True,
        generate_fn=lambda q, hits: (_ for _ in ()).throw(RuntimeError("llm down")),
        verify_fn=lambda a, hits: "accept",
    )
    out = run_rag_graph(graph, "CORS")
    assert out["status"] == "failed"
    assert "generate: llm down" in out["error"]
    assert out["trace"][-1] == "fallback"
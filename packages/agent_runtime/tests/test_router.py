from agent_runtime.router import is_simple, route_question


def test_simple_question_routes_fast():
    assert is_simple("CORS 是什么")
    assert route_question("CORS 是什么") == "fast"


def test_multi_hop_question_routes_agent():
    assert not is_simple("CORS 和 CSRF 有什么区别？")
    assert route_question("CORS 和 CSRF 有什么区别？") == "agent"


def test_follow_up_wording_does_not_route_fast():
    assert not is_simple("那它呢？")
    assert not is_simple("这个怎么配置？")


def test_any_history_forces_agent_loop():
    history = [{"role": "user", "content": "上一轮"}]
    assert route_question("CORS 是什么", history=history) == "agent"
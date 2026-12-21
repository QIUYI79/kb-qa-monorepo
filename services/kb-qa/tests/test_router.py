from app.agent.router import is_simple

def test_single_intent_is_simple():
    assert is_simple("CORS 是什么") is True

def test_multi_hop_is_not_simple():
    assert is_simple("CORS 和 CSRF 有什么区别") is False
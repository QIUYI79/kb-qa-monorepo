from interview_agent.clarify import detect_clarification


def test_mock_missing_profile_asks_for_role_or_resume():
    prompt = detect_clarification("开始面试吧", mode="mock")
    assert prompt is not None
    assert "目标岗位" in prompt


def test_mock_with_role_or_history_proceeds():
    assert detect_clarification("开始面试吧", mode="mock", role="Python 后端") is None
    assert detect_clarification(
        "开始面试吧",
        mode="mock",
        history=[{"role": "assistant", "content": "上一题"}],
    ) is None


def test_qa_vague_request_asks_for_context():
    prompt = detect_clarification("帮我准备一下？", mode="qa")
    assert prompt is not None
    assert "哪方面" in prompt
    assert detect_clarification("帮我看看简历", mode="qa") is not None


def test_qa_normal_question_or_provided_role_is_not_intercepted():
    assert detect_clarification("CORS 是什么", mode="qa") is None
    assert detect_clarification("帮我准备一下", mode="qa", role="AI 应用开发实习") is None
    assert detect_clarification(
        "帮我准备一下",
        mode="qa",
        history=[{"role": "user", "content": "我想面 AI Agent"}],
    ) is None
    assert detect_clarification("今天天气怎么样", mode="qa") is None
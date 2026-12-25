"""Prompt variant switch for ch5 A/B experiment."""
from __future__ import annotations

from interview_agent.prompts import (
    MOCK_INSTRUCTIONS,
    QA_INSTRUCTIONS,
    QA_INSTRUCTIONS_STRICT,
    build_interview_instructions,
)


def test_prompt_variant_default_and_strict(monkeypatch):
    monkeypatch.delenv("PROMPT_VARIANT", raising=False)
    assert build_interview_instructions("qa") == QA_INSTRUCTIONS
    monkeypatch.setenv("PROMPT_VARIANT", "strict")
    assert build_interview_instructions("qa") == QA_INSTRUCTIONS_STRICT
    assert "资料中未提及" in QA_INSTRUCTIONS_STRICT
    assert build_interview_instructions("mock") == MOCK_INSTRUCTIONS
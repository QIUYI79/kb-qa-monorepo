"""问题拆解 decompose + HyDE 单测（3.5 / 3.6）。用假 LLM，不联网。"""
import pytest

from app.services import decompose as dm
from app.services import query_rewrite as qr


class FakeLLM:
    def __init__(self, out=None, exc=None):
        self.out, self.exc = out, exc
        self.calls = []

    def chat(self, messages, **extra):
        self.calls.append((messages, extra))
        if self.exc:
            raise self.exc
        return self.out


# ───────────────────────── decompose ─────────────────────────

def test_should_decompose_detects_compare_and_multi_hop():
    assert dm.should_decompose("CORS 和 CSRF 有什么区别？")
    assert dm.should_decompose("简单请求和预检请求分别是什么，有什么区别？")
    assert dm.should_decompose("预检请求和实际请求谁先发，以及怎么减少预检次数？")
    assert not dm.should_decompose("CORS 是什么？")
    assert not dm.should_decompose("预热请求")          # 太短


def test_decompose_disabled_returns_original(monkeypatch):
    monkeypatch.delenv("QUERY_DECOMPOSE", raising=False)
    assert dm.decompose("CORS 和 CSRF 有什么区别？", llm=FakeLLM('["a","b"]')) == \
        ["CORS 和 CSRF 有什么区别？"]


def test_decompose_parses_json_array(monkeypatch):
    monkeypatch.setenv("QUERY_DECOMPOSE", "1")
    llm = FakeLLM('好的：["CORS 是什么", "CSRF 是什么"]')
    assert dm.decompose("CORS 和 CSRF 有什么区别？", llm=llm) == ["CORS 是什么", "CSRF 是什么"]


@pytest.mark.parametrize("bad", ["不是 JSON", '["只有一条"]', '["a","b","c","d","e"]',
                                 '{"q": ["a","b"]}', ""])
def test_decompose_falls_back_on_bad_output(monkeypatch, bad):
    monkeypatch.setenv("QUERY_DECOMPOSE", "1")
    q = "CORS 和 CSRF 有什么区别？"
    assert dm.decompose(q, llm=FakeLLM(bad)) == [q]


def test_decompose_falls_back_on_llm_exception(monkeypatch):
    monkeypatch.setenv("QUERY_DECOMPOSE", "1")
    q = "CORS 和 CSRF 有什么区别？"
    assert dm.decompose(q, llm=FakeLLM(exc=RuntimeError("boom"))) == [q]


def test_decompose_skips_when_no_need(monkeypatch):
    monkeypatch.setenv("QUERY_DECOMPOSE", "1")
    llm = FakeLLM('["a","b"]')
    assert dm.decompose("CORS 是什么？", llm=llm) == ["CORS 是什么？"]
    assert llm.calls == []


# ───────────────────────── hyde ─────────────────────────

def test_hyde_disabled_returns_empty(monkeypatch):
    monkeypatch.delenv("HYDE", raising=False)
    assert qr.hyde("CORS 是什么？", llm=FakeLLM("假想答案")) == ""


def test_hyde_enabled_returns_generated_paragraph(monkeypatch):
    monkeypatch.setenv("HYDE", "1")
    llm = FakeLLM("  CORS 是一种跨源资源共享机制，通过响应头授权。 ")
    assert qr.hyde("CORS 是什么？", llm=llm) == "CORS 是一种跨源资源共享机制，通过响应头授权。"
    assert llm.calls and llm.calls[0][1].get("max_tokens") == 256


def test_hyde_failure_falls_back_to_empty(monkeypatch):
    monkeypatch.setenv("HYDE", "1")
    assert qr.hyde("CORS 是什么？", llm=FakeLLM(exc=RuntimeError("boom"))) == ""
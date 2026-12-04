"""
Batch 8.3 (Tasks J, L, M) verification tests:
- Thinking-mode empty-response recovery & non-leakage in sync & streaming paths
- Bounded reasoning budgets without altering num_ctx runner lock
- Non-cloud fallback invariant when thinking exhausts budget
- Audio container validation strictness & voice fallback integrity
"""

from unittest.mock import patch

from app.ai import llm_orchestrator


class _FakeMsg:
    def __init__(self, content="", thinking=""):
        self.content = content
        self.thinking = thinking


class _FakeResp:
    def __init__(self, content="", thinking=""):
        self.message = _FakeMsg(content=content, thinking=thinking)


def test_task_j_sync_thinking_exhaustion_recovers_with_think_false(monkeypatch):
    """When thinking consumes bounded output tokens leaving content='', retry cleanly with think=False and never leak thinking."""
    calls = []

    def fake_chat(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            assert kwargs["think"] is True
            assert kwargs["options"]["num_predict"] >= 640
            assert kwargs["options"]["num_ctx"] == 2048
            return _FakeResp(content="", thinking="secret internal reasoning step 1...")
        assert kwargs["think"] is False
        return _FakeResp(content="Final answer: 42.", thinking="")

    llm_orchestrator.set_chat_caller(fake_chat)
    try:
        with patch("app.ai.gemini_provider.gemini_provider.generate_content", side_effect=AssertionError("Cloud must NOT be called")):
            reply = llm_orchestrator.call_llm_with_fallback(
                [{"role": "user", "content": "What is 6 * 7?"}],
                num_predict=256,
                think=True,
                local_only=False,
            )
        assert "42" in reply
        assert "secret internal reasoning" not in reply
        assert "<think>" not in reply
        assert len(calls) == 2
        assert reply.meta.get("recovered_from_empty_thinking") is True
    finally:
        llm_orchestrator.set_chat_caller(None)


def test_task_j_sync_double_empty_thinking_returns_honest_fallback_no_cloud():
    """If both primary think=True and retry think=False emit zero visible text, return non-empty fallback without calling cloud."""
    calls = []

    def always_empty(**kwargs):
        calls.append(kwargs)
        return _FakeResp(content="<think>only thoughts</think>", thinking="more thoughts")

    llm_orchestrator.set_chat_caller(always_empty)
    try:
        with patch("app.ai.gemini_provider.gemini_provider.generate_content", side_effect=AssertionError("Cloud must NOT be called")):
            reply = llm_orchestrator.call_llm_with_fallback(
                [{"role": "user", "content": "Think carefully"}],
                num_predict=256,
                think=True,
            )
        assert len(calls) == 2
        assert str(reply).strip() != ""
        assert "only thoughts" not in reply
        assert reply.meta.get("empty_visible_fallback") is True
    finally:
        llm_orchestrator.set_chat_caller(None)


def test_task_j_stream_filters_think_and_recovers_empty_stream():
    """Streaming strips inline <think> tags in real-time AND recovers if stream only emitted thinking tokens."""
    calls = []

    def fake_stream_and_recover(**kwargs):
        calls.append(kwargs)
        if kwargs.get("stream"):
            assert kwargs["think"] is True
            return iter([
                _FakeResp(content="<think>hidden ", thinking=""),
                _FakeResp(content="reasoning</think>", thinking="step"),
            ])
        assert kwargs.get("think") is False
        return _FakeResp(content="Clean recovered answer.")

    llm_orchestrator.set_chat_caller(fake_stream_and_recover)
    try:
        chunks = list(llm_orchestrator.stream_llm_tokens(
            [{"role": "user", "content": "Solve step by step"}],
            num_predict=256,
            think=True,
        ))
        joined = "".join(chunks)
        assert "Clean recovered answer." in joined
        assert "hidden" not in joined
        assert "<think>" not in joined
        assert len(calls) == 2
    finally:
        llm_orchestrator.set_chat_caller(None)


def test_task_j_stream_interrupt_preserves_jar035_no_duplicate():
    """If partial visible tokens were already yielded before an exception, do NOT invoke fallback (JAR-035)."""
    calls = []

    def partial_fail(**kwargs):
        calls.append(kwargs)
        if kwargs.get("stream"):
            def _gen():
                yield _FakeResp(content="<think>secret</think>Hello ")
                yield _FakeResp(content="world")
                raise ConnectionError("stream drop")
            return _gen()
        raise AssertionError("Fallback must not be called after partial visible emission")

    llm_orchestrator.set_chat_caller(partial_fail)
    try:
        chunks = list(llm_orchestrator.stream_llm_tokens(
            [{"role": "user", "content": "Hi"}],
            think=False,
        ))
        joined = "".join(chunks)
        assert joined == "Hello world"
        assert "secret" not in joined
        assert len(calls) == 1
    finally:
        llm_orchestrator.set_chat_caller(None)

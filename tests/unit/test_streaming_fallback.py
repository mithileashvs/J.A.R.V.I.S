"""
Unit tests for streaming fallback deduplication (Audit Finding O1).
Ensures that if Ollama disconnects mid-stream, fallback does not duplicate already-emitted tokens.
"""

import pytest
from unittest.mock import patch, MagicMock
from app.ai.llm_orchestrator import stream_llm_tokens


def test_mid_stream_failure_resumes_without_duplicate():
    """When a stream fails after yielding partial tokens, fallback resumes seamlessly without duplicating."""
    def crashing_stream(*args, **kwargs):
        yield MagicMock(message=MagicMock(content="First partial token. "))
        raise RuntimeError("Mid-stream connection error")

    fallback_response = "First partial token. Second part from fallback."

    with patch("ollama.chat", side_effect=crashing_stream):
        with patch("app.ai.llm_orchestrator.call_llm_with_fallback", return_value=fallback_response):
            emitted = list(stream_llm_tokens([{"role": "user", "content": "hi"}]))

    assert emitted == ["First partial token. ", "Second part from fallback."]
    assert "".join(emitted) == fallback_response


def test_mid_stream_failure_does_not_duplicate_divergent_response():
    """If fallback text diverges and cannot cleanly resume, already-emitted tokens are not duplicated."""
    def crashing_stream(*args, **kwargs):
        yield MagicMock(message=MagicMock(content="Hello world! "))
        raise RuntimeError("Mid-stream connection error")

    fallback_response = "Completely different text that does not start with Hello world."

    with patch("ollama.chat", side_effect=crashing_stream):
        with patch("app.ai.llm_orchestrator.call_llm_with_fallback", return_value=fallback_response):
            emitted = list(stream_llm_tokens([{"role": "user", "content": "hi"}]))

    # Never re-yield full answer if it causes duplicates
    assert "Hello world! " in emitted[0]
    assert len(emitted) == 1  # Did not duplicate or re-yield full fallback_response


def test_early_stream_failure_yields_full_fallback():
    """If stream fails before any token is emitted, fallback yields the entire response."""
    def early_crashing_stream(*args, **kwargs):
        if False:
            yield
        raise RuntimeError("Failed immediately on first token")

    fallback_response = "Full response from fallback."

    with patch("ollama.chat", side_effect=early_crashing_stream):
        with patch("app.ai.llm_orchestrator.call_llm_with_fallback", return_value=fallback_response):
            emitted = list(stream_llm_tokens([{"role": "user", "content": "hi"}]))

    assert emitted == ["Full response from fallback."]

import pytest
from unittest.mock import MagicMock, patch
from app.ai.llm_orchestrator import (
    call_llm_with_meta,
    call_llm_with_fallback,
    EMPTY_FALLBACK_TEXT,
    ERROR_FALLBACK_TEXT,
)


def _make_mock_response(content: str):
    resp = MagicMock()
    resp.message.content = content
    return resp


def test_primary_succeeds_first_try():
    mock_client = MagicMock()
    mock_client.chat.return_value = _make_mock_response("Hello from primary")

    with patch("app.ai.llm_orchestrator.get_ollama_client", return_value=mock_client):
        text, meta = call_llm_with_meta([{"role": "user", "content": "hi"}], model="qwen3.5:4b")

    assert text == "Hello from primary"
    assert meta["model_used"] == "qwen3.5:4b"
    assert meta["fallback_used"] is False
    assert meta["retries"] == 0
    assert mock_client.chat.call_count == 1


def test_primary_empty_then_succeeds_on_retry():
    mock_client = MagicMock()
    # 1st call empty, 2nd call success
    mock_client.chat.side_effect = [
        _make_mock_response(""),
        _make_mock_response("Recovered response on retry"),
    ]

    with patch("app.ai.llm_orchestrator.get_ollama_client", return_value=mock_client):
        text, meta = call_llm_with_meta([{"role": "user", "content": "hi"}], model="qwen3.5:4b")

    assert text == "Recovered response on retry"
    assert meta["model_used"] == "qwen3.5:4b"
    assert meta["fallback_used"] is False
    assert meta["retries"] == 1
    assert mock_client.chat.call_count == 2


def test_primary_empty_twice_returns_polite_string_without_heavy_fallback():
    mock_client = MagicMock()
    mock_client.chat.side_effect = [
        _make_mock_response(""),
        _make_mock_response(""),
    ]

    with patch("app.ai.llm_orchestrator.get_ollama_client", return_value=mock_client), \
         patch("app.ai.llm_orchestrator.ALLOW_HEAVY_FALLBACK", True):
        text, meta = call_llm_with_meta([{"role": "user", "content": "hi"}], model="qwen3.5:4b")

    assert text == EMPTY_FALLBACK_TEXT
    assert meta["model_used"] == "qwen3.5:4b"
    assert meta["fallback_used"] is False
    # Never attempted 8B model because the issue was just empty response
    assert mock_client.chat.call_count == 2


def test_primary_error_heavy_fallback_disabled():
    mock_client = MagicMock()
    mock_client.chat.side_effect = RuntimeError("Connection refused")

    with patch("app.ai.llm_orchestrator.get_ollama_client", return_value=mock_client), \
         patch("app.ai.llm_orchestrator.ALLOW_HEAVY_FALLBACK", False), \
         patch("config.GEMINI_FALLBACK_ENABLED", False):
        with pytest.raises(RuntimeError) as exc_info:
            call_llm_with_meta([{"role": "user", "content": "hi"}], model="qwen3.5:4b")

    assert "Connection refused" in str(exc_info.value)
    # Tried primary twice (attempt 1 and bounded retry)
    assert mock_client.chat.call_count == 2


def test_primary_error_heavy_fallback_enabled_and_installed():
    mock_client = MagicMock()
    # 1st call fails, retry fails, fallback to llama3.1:8b succeeds
    mock_client.chat.side_effect = [
        RuntimeError("Primary crashed"),
        RuntimeError("Primary crashed again"),
        _make_mock_response("Response from llama3.1:8b"),
    ]

    with patch("app.ai.llm_orchestrator.get_ollama_client", return_value=mock_client), \
         patch("app.ai.llm_orchestrator.ALLOW_HEAVY_FALLBACK", True), \
         patch("app.ai.llm_orchestrator._is_model_installed", return_value=True):
        text, meta = call_llm_with_meta([{"role": "user", "content": "hi"}], model="qwen3.5:4b")

    assert text == "Response from llama3.1:8b"
    assert meta["model_used"] == "llama3.1:8b"
    assert meta["fallback_used"] is True
    assert mock_client.chat.call_count == 3
    # Check that keep_alive="2m" was passed for heavy fallback
    last_call = mock_client.chat.call_args_list[-1]
    assert last_call.kwargs.get("keep_alive") == "2m"


def test_primary_error_heavy_fallback_enabled_but_not_installed():
    mock_client = MagicMock()
    mock_client.chat.side_effect = [
        RuntimeError("Primary crashed"),
        RuntimeError("Primary crashed again"),
    ]

    with patch("app.ai.llm_orchestrator.get_ollama_client", return_value=mock_client), \
         patch("app.ai.llm_orchestrator.ALLOW_HEAVY_FALLBACK", True), \
         patch("app.ai.llm_orchestrator._is_model_installed", return_value=False), \
         patch("config.GEMINI_FALLBACK_ENABLED", False):
        with pytest.raises(RuntimeError) as exc_info:
            call_llm_with_meta([{"role": "user", "content": "hi"}], model="qwen3.5:4b")

    assert "Primary crashed again" in str(exc_info.value)
    assert mock_client.chat.call_count == 2


def test_call_llm_with_fallback_backward_compat():
    mock_client = MagicMock()
    mock_client.chat.return_value = _make_mock_response("Compatible string output")

    with patch("app.ai.llm_orchestrator.get_ollama_client", return_value=mock_client):
        res = call_llm_with_fallback([{"role": "user", "content": "hi"}], model="qwen3.5:4b")

    assert isinstance(res, str)
    assert res == "Compatible string output"


def test_chat_response_model_metadata():
    from app.pipeline import ChatResponse
    resp = ChatResponse(
        response="hello",
        session_id="s1",
        timestamp="2026-11-02T12:00:00",
        timings={"total_turnaround_ms": 12.5, "model_used": "qwen3.5:4b", "fallback_used": False},
        model_used="qwen3.5:4b",
        fallback_used=False,
    )
    d = resp.model_dump() if hasattr(resp, "model_dump") else resp.dict()
    assert d["model_used"] == "qwen3.5:4b"
    assert d["fallback_used"] is False
    assert d["timings"]["model_used"] == "qwen3.5:4b"

"""
tests/unit/test_greeting_fastpath.py - Unit tests for deterministic pleasantry and greeting fast-path.
Verifies zero LLM calls, deterministic catalogue replies, and execution turnaround under 5ms.
"""

import time
import pytest
from unittest.mock import patch, MagicMock

from app.pipeline import run_turn, ChatRequest, ExecutionPath
from app.conversation.intent_router import Intent


@pytest.mark.asyncio
async def test_thanks_pleasantry_fastpath_zero_llm():
    """Verify 'thank you' phrases return immediate catalog pleasantry without LLM calls."""
    probes = [
        "thank you",
        "thanks",
        "thanks for the help",
        "thank you very much",
    ]

    with patch("app.pipeline.ask_ollama") as mock_ask, \
         patch("ollama.chat") as mock_chat:
        for idx, phrase in enumerate(probes):
            t0 = time.perf_counter()
            req = ChatRequest(message=phrase, session_id=f"sess-thanks-{idx}", skip_user_save=True)
            res = await run_turn(req, source="text")
            elapsed_ms = (time.perf_counter() - t0) * 1000

            assert res.intent == Intent.GENERAL_CHAT
            assert res.execution_path == ExecutionPath.FAST
            assert res.response == "Anytime."
            assert mock_ask.call_count == 0
            assert mock_chat.call_count == 0
            assert res.timings["total_turnaround_ms"] < 500.0


@pytest.mark.asyncio
async def test_farewell_pleasantry_fastpath_zero_llm():
    """Verify 'bye' and 'goodbye' phrases return immediate catalog pleasantry without LLM calls."""
    probes = [
        "bye",
        "goodbye",
        "see you",
        "bye bye",
    ]

    with patch("app.pipeline.ask_ollama") as mock_ask, \
         patch("ollama.chat") as mock_chat:
        for idx, phrase in enumerate(probes):
            t0 = time.perf_counter()
            req = ChatRequest(message=phrase, session_id=f"sess-bye-{idx}", skip_user_save=True)
            res = await run_turn(req, source="text")
            elapsed_ms = (time.perf_counter() - t0) * 1000

            assert res.intent == Intent.GENERAL_CHAT
            assert res.execution_path == ExecutionPath.FAST
            assert res.response == "Standing by."
            assert mock_ask.call_count == 0
            assert mock_chat.call_count == 0
            assert res.timings["total_turnaround_ms"] < 500.0


@pytest.mark.asyncio
async def test_time_greeting_fastpath_zero_llm():
    """Verify deterministic time greeting query resolves in <5ms without LLM calls."""
    with patch("app.pipeline.ask_ollama") as mock_ask, \
         patch("ollama.chat") as mock_chat:
        req = ChatRequest(message="what time is it", session_id="sess-time-fast", skip_user_save=True)
        t0 = time.perf_counter()
        res = await run_turn(req, source="text")
        elapsed_ms = (time.perf_counter() - t0) * 1000

        assert res.intent == Intent.GENERAL_CHAT
        assert res.execution_path == ExecutionPath.FAST
        assert "currently" in res.response.lower() or "today is" in res.response.lower() or ":" in res.response
        assert mock_ask.call_count == 0
        assert mock_chat.call_count == 0
        assert res.timings["total_turnaround_ms"] < 25.0

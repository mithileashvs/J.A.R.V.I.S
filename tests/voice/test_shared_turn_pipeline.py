"""
Tests for shared turn pipeline (Task 5).
Validates:
1. Parity: run_turn(..., source="text") vs run_turn(..., source="voice") produces
   identical intent, execution path, and response.
2. Memory context parity: both text and voice turns read the same unified memory context.
3. Single message save: voice turn writes exactly 1 user + 1 assistant message to DB (no duplication).
4. Streaming token sink: token_sink is called chunk-by-chunk during voice turns.
"""

import asyncio
from unittest.mock import MagicMock, patch
import pytest

from app.conversation.intent_router import Intent
from app.main import (
    chat,
)
from app.pipeline import (
    ChatRequest,
    ChatResponse,
    ExecutionPath,
    TurnResult,
    run_turn,
    _handle_phase3_intent,
)
from app.memory import get_history
from app.memory.unified_memory import unified_memory


@pytest.mark.asyncio
async def test_parity_text_and_voice_system_command():
    """1. Parity: text and voice turns on system commands produce identical intent, execution path, and tool call."""
    # Deterministic time query
    res_text = await run_turn(ChatRequest(message="what time is it", session_id="test-parity-time-text"), source="text")
    res_voice = await run_turn(ChatRequest(message="what time is it", session_id="test-parity-time-voice"), source="voice")

    assert res_text.intent == res_voice.intent == Intent.GENERAL_CHAT
    assert res_text.execution_path == res_voice.execution_path == ExecutionPath.FAST
    assert res_text.response == res_voice.response
    assert "It is currently" in res_text.response or "Today is" in res_text.response

    # System tool command (open notepad)
    mock_intent_res = MagicMock(
        intent=Intent.APP_LAUNCH,
        confidence=0.98,
        requires_tools=True,
    )
    with patch("app.pipeline.classify_intent", return_value=mock_intent_res):
        with patch("app.pipeline._handle_phase3_intent", return_value="Launched notepad successfully.") as mock_phase3:
            t_text = await run_turn(ChatRequest(message="open notepad", session_id="test-notepad-text"), source="text")
            t_voice = await run_turn(ChatRequest(message="open notepad", session_id="test-notepad-voice"), source="voice")

            assert t_text.intent == t_voice.intent == Intent.APP_LAUNCH
            assert t_text.response == t_voice.response == "Launched notepad successfully."
            assert mock_phase3.call_count == 2


@pytest.mark.asyncio
async def test_memory_context_parity():
    """2. Memory context parity: text and voice turns read identical memory context state."""
    unified_memory.upsert_semantic_fact(
        key="project_test_stack",
        content="This project uses FastAPI with SQLite and Ollama.",
        subcategory="technical_knowledge",
        user_id="test_user_parity",
    )

    with patch("app.pipeline.ask_ollama", return_value="Confirmed FastAPI stack."):
        res_text = await run_turn(
            ChatRequest(message="What stack does this project use?", session_id="sess-mem-parity-text", user_id="test_user_parity"),
            source="text",
        )
        res_voice = await run_turn(
            ChatRequest(message="What stack does this project use?", session_id="sess-mem-parity-voice", user_id="test_user_parity"),
            source="voice",
        )

        assert res_text.timings["memories_selected"] == res_voice.timings["memories_selected"]
        assert res_text.timings["memory_injection_status"] == res_voice.timings["memory_injection_status"]
        assert res_text.timings["memory_injection_status"] == "injected"
        assert res_text.timings["memories_selected"] >= 1


@pytest.mark.asyncio
async def test_single_message_save():
    """3. Single message save: voice turn writes exactly 1 user + 1 assistant message to DB."""
    session_id = "sess-single-save-check"

    with patch("app.pipeline.ask_ollama", return_value="I am ready to help."):
        turn = await run_turn(
            ChatRequest(message="hello jarvis", session_id=session_id),
            source="voice",
        )

    assert turn.response == "I am ready to help."
    history = get_history(session_id)
    assert len(history) == 2, f"Expected exactly 2 messages in DB (1 user, 1 assistant), found {len(history)}"
    assert history[0]["role"] == "user"
    assert history[0]["content"] == "hello jarvis"
    assert history[1]["role"] == "assistant"
    assert history[1]["content"] == "I am ready to help."


@pytest.mark.asyncio
async def test_streaming_token_sink_called_chunk_by_chunk():
    """4. Streaming token sink: tokens are fed to token_sink chunk-by-chunk during voice turn."""
    received_tokens = []

    async def mock_token_sink(tok: str):
        received_tokens.append(tok)

    mock_chunks = ["Greetings, ", "all systems ", "are operating ", "normally."]

    mock_intent_res = MagicMock(
        intent=Intent.GENERAL_CHAT,
        confidence=1.0,
        requires_tools=False,
    )

    with patch("app.pipeline.classify_intent", return_value=mock_intent_res):
        with patch("app.ai.llm_orchestrator.stream_llm_tokens", return_value=iter(mock_chunks)):
            turn = await run_turn(
                ChatRequest(message="tell me a brief story", session_id="sess-streaming-sink"),
                source="voice",
                token_sink=mock_token_sink,
            )

    assert received_tokens == mock_chunks, f"Expected {mock_chunks}, got {received_tokens}"
    assert turn.response == "".join(mock_chunks).strip()


@pytest.mark.asyncio
async def test_chat_endpoint_wrapper():
    """Verify @app.post('/chat') wraps run_turn and returns ChatResponse with all fields."""
    with patch("app.pipeline.ask_ollama", return_value="Chat endpoint works."):
        resp = await chat(ChatRequest(message="test chat wrapper", session_id="sess-chat-wrap"))
        assert isinstance(resp, ChatResponse)
        assert resp.response == "Chat endpoint works."
        assert resp.session_id == "sess-chat-wrap"
        assert resp.intent is not None
        assert resp.execution_path is not None

"""
Phase 2 Permanent Regression Tests: Exact LLM Call Counts.
Asserts that deterministic routing, fastpath execution, and single-pass
turn handling make zero unnecessary classification or generation calls.
"""

import pytest
import uuid
from unittest.mock import patch
from app.pipeline import run_turn, ChatRequest, TurnResult
import app.ai.llm_orchestrator as llm_orchestrator


@pytest.mark.asyncio
async def test_call_count_app_launch():
    # Simple tool command: 0 classification LLM calls, 0 generation LLM calls
    call_count = 0

    def fake_chat_call(client, **kwargs):
        nonlocal call_count
        call_count += 1
        return {"message": {"content": "ok"}}

    with patch.object(llm_orchestrator, "_chat_call", side_effect=fake_chat_call):
        req = ChatRequest(message="Open VS Code.", session_id=f"test-cc-{uuid.uuid4().hex[:6]}")
        res = await run_turn(req)
        assert res.intent.value == "APP_LAUNCH" or res.intent == "APP_LAUNCH"
        assert call_count == 0, f"Expected 0 LLM calls for APP_LAUNCH, got {call_count}"


@pytest.mark.asyncio
async def test_call_count_check_ollama():
    # Deterministic system status query: 0 classification calls, 0 generation calls
    call_count = 0

    def fake_chat_call(client, **kwargs):
        nonlocal call_count
        call_count += 1
        return {"message": {"content": "ok"}}

    with patch.object(llm_orchestrator, "_chat_call", side_effect=fake_chat_call):
        req = ChatRequest(message="Check whether Ollama is running.", session_id=f"test-cc-{uuid.uuid4().hex[:6]}")
        res = await run_turn(req)
        assert "ollama" in res.response.lower()
        assert call_count == 0, f"Expected 0 LLM calls for Check Ollama, got {call_count}"


@pytest.mark.asyncio
async def test_call_count_open_project_folder():
    # Deterministic file operation query: 0 classification calls, 0 generation calls
    call_count = 0

    def fake_chat_call(client, **kwargs):
        nonlocal call_count
        call_count += 1
        return {"message": {"content": "ok"}}

    with patch.object(llm_orchestrator, "_chat_call", side_effect=fake_chat_call):
        req = ChatRequest(message="I need to open my project folder.", session_id=f"test-cc-{uuid.uuid4().hex[:6]}")
        res = await run_turn(req)
        assert "project folder" in res.response.lower()
        assert call_count == 0, f"Expected 0 LLM calls for open project folder, got {call_count}"


@pytest.mark.asyncio
async def test_call_count_pure_question_no_duplicate_classification():
    # Conversational QA: exactly 1 generation call, 0 classification calls
    call_count = 0
    call_formats = []

    def fake_chat_call(client, **kwargs):
        nonlocal call_count
        call_count += 1
        call_formats.append(kwargs.get("format", "text"))
        return {"message": {"content": "An operating system manages hardware and software resources."}}

    with patch.object(llm_orchestrator, "_chat_call", side_effect=fake_chat_call):
        req = ChatRequest(message="What is an operating system?", session_id=f"test-cc-{uuid.uuid4().hex[:6]}")
        res = await run_turn(req)
        assert res.intent.value == "GENERAL_CHAT" or res.intent == "GENERAL_CHAT"
        assert call_count == 1, f"Expected exactly 1 LLM call (generation only), got {call_count}"
        assert "json" not in call_formats, "Did not expect JSON classification call"

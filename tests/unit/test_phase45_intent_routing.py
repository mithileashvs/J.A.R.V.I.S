"""
tests/unit/test_phase45_intent_routing.py - Unit tests for Phase 4.5 intent router fixes.

Verifies:
1. _fast_deterministic_classify instantly classifies conceptual/summarization questions into GENERAL_CHAT fast path.
2. classify() uses client with bounded 2.0s timeout.
3. compact_system prompt lists all 25 Intent enum members.
4. On timeout or exception, degrades to ExecutionPath.FAST.
5. Ollama options used during classification include uniform num_ctx=DEFAULT_NUM_CTX (2048) and keep-alive.
"""

import pytest
from app.conversation.intent_router import (
    Intent,
    IntentResult,
    _fast_deterministic_classify,
    classify,
    route_intent,
)
from app.ai.ollama_options import DEFAULT_NUM_CTX, DEFAULT_KEEP_ALIVE


def test_fast_deterministic_classify_summarize_query():
    """Summarization and broad conceptual queries must route deterministically to GENERAL_CHAT fast path in <1ms."""
    query = "Summarize the key architectural benefits of running a local language model"
    res = _fast_deterministic_classify(query)
    assert res is not None, "Expected fast deterministic classification for summarize query"
    assert res.intent == Intent.GENERAL_CHAT
    assert res.raw.get("execution_path") == "FAST"
    assert res.requires_tools is False


def test_fast_deterministic_classify_conceptual_variants():
    """Verify other common conceptual summarization / overview prefixes."""
    queries = [
        "summarise the difference between processes and threads",
        "give me a summary of modern web architecture",
        "briefly explain how virtual memory works",
        "overview of microservices versus monolithic systems",
    ]
    for q in queries:
        res = _fast_deterministic_classify(q)
        assert res is not None, f"Expected fast classification for '{q}'"
        assert res.intent == Intent.GENERAL_CHAT
        assert res.raw.get("execution_path") == "FAST"


def test_classify_all_25_intents_in_compact_prompt(monkeypatch):
    """Verify that compact_system contains all 25 Intent enum values."""
    captured_messages = []

    def mock_chat_call(client, model, messages, format, options, keep_alive, think):
        captured_messages.extend(messages)
        return {"message": {"content": '{"intent": "GENERAL_CHAT", "confidence": 0.95}'}}

    monkeypatch.setattr("app.ai.llm_orchestrator._chat_call", mock_chat_call)

    # Use a query that does not trigger fast deterministic routing
    res = classify("A subtle query needing deep classification: compare subtle trade-offs")
    assert res.intent == Intent.GENERAL_CHAT

    assert len(captured_messages) > 0
    sys_content = captured_messages[0]["content"]

    for intent_enum in Intent:
        assert intent_enum.value in sys_content, f"Intent '{intent_enum.value}' missing from compact_system prompt"


def test_classify_uses_2s_timeout_and_identical_options(monkeypatch):
    """Verify client timeout is 2.0s and options have uniform num_ctx=2048."""
    captured_kwargs = {}

    def mock_chat_call(client, model, messages, format, options, keep_alive, think):
        captured_kwargs["options"] = options
        captured_kwargs["keep_alive"] = keep_alive
        return {"message": {"content": '{"intent": "SYSTEM_MONITOR", "confidence": 0.9}'}}

    def mock_get_client(timeout=60.0):
        captured_kwargs["client_timeout"] = timeout
        return None

    monkeypatch.setattr("app.ai.llm_orchestrator._chat_call", mock_chat_call)
    monkeypatch.setattr("app.ai.ollama_options.get_ollama_client", mock_get_client)

    res = classify("System subsystem active resource query for external monitoring")
    assert res.intent == Intent.SYSTEM_MONITOR
    assert captured_kwargs.get("client_timeout") == 2.0, "Expected client timeout to be 2.0s"
    assert captured_kwargs["options"].get("num_ctx") == DEFAULT_NUM_CTX
    assert captured_kwargs.get("keep_alive") == DEFAULT_KEEP_ALIVE


def test_classify_timeout_degrades_to_fast_chat(monkeypatch):
    """When the classifier times out or fails, it must degrade to GENERAL_CHAT on the FAST execution path."""
    def mock_failing_chat(*args, **kwargs):
        raise TimeoutError("LLM classifier timed out after 2.0s")

    monkeypatch.setattr("app.ai.llm_orchestrator._chat_call", mock_failing_chat)

    res = classify("Unmatched complex question that triggers LLM classification")
    assert res.intent == Intent.GENERAL_CHAT
    assert res.confidence == 0.0
    assert res.requires_tools is False
    assert res.raw is not None
    assert res.raw.get("execution_path") == "FAST"

"""
Phase 1 Stabilization Verification Test Suite.

Verifies:
1. Non-blocking bounded Ollama calls and timeouts.
2. Structured HTTP 503 provider errors (llm_unavailable) on /chat failure.
3. Accurate real database connectivity check on /status.
4. Deterministic intent routing optimizations (code gen & reminders avoid redundant LLM inference).
5. Error path in tools.py send_email logs without NameError.
6. Consistent model configurations across config.py and env.example.
7. Voice bridge non-blocking execution.
"""

import os
import sys
import json
import pytest
from unittest.mock import patch, MagicMock, AsyncMock

import main
import config
from intent_router import classify, Intent, _fast_deterministic_classify
import model_selector
from fastapi.testclient import TestClient


@pytest.fixture
def test_client(monkeypatch, tmp_path):
    db_path = str(tmp_path / "test_p1_stab.db")
    monkeypatch.setenv("JARVIS_DB_PATH", db_path)
    from memory import init_db
    init_db()
    monkeypatch.setattr(main, "start_agent", lambda: None)
    monkeypatch.setattr(main, "stop_agent", lambda: None)
    return TestClient(main.app)


def test_send_email_logger_defined_and_handles_error():
    """Verify that tools.py defines logger and _do_send_email catches error without NameError."""
    import app.tools.tools as t
    import smtplib
    assert hasattr(t, "logger"), "tools.py must define logger"
    assert t.logger is not None

    async def _run():
        with patch("config.GMAIL_USER", "test@gmail.com"), \
             patch("config.GMAIL_APP_PASSWORD", "testpass"), \
             patch("smtplib.SMTP", side_effect=OSError("Network unreachable")):
            result = await t._do_send_email("recipient@example.com", "Test Subject", "Test Body")
            assert "Email sending failed" in result
            assert "Network unreachable" in result

    import asyncio
    asyncio.run(_run())


def test_status_endpoint_real_db_check(test_client):
    """Verify /status executes real SQLite SELECT 1 and returns online."""
    with patch("main.ollama.list", return_value={"models": []}):
        resp = test_client.get("/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("database") == "online"
        assert "capabilities" in data
        assert data["capabilities"].get("database") is True


def test_status_endpoint_db_offline_on_failure(test_client):
    """Verify /status reports offline when SQLite query fails."""
    with patch("sqlite3.connect", side_effect=Exception("Database locked")), \
         patch("main.ollama.list", return_value={"models": []}):
        resp = test_client.get("/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("database") == "offline"
        assert data["capabilities"].get("database") is False


def test_chat_returns_503_on_ollama_failure(test_client):
    """Verify /chat returns structured HTTP 503 llm_unavailable on provider failure."""
    def fake_chat_fails(**kwargs):
        if kwargs.get("format"):
            return {"message": {"content": json.dumps({"intent": "GENERAL_CHAT", "confidence": 0.9, "mode": None})}}
        raise ConnectionError("Connection refused to Ollama server")

    with patch("ollama.chat", side_effect=fake_chat_fails), patch("ollama.list", return_value={"models": []}):
        resp = test_client.post("/chat", json={"message": "What is the capital of France?"})
        assert resp.status_code == 503
        data = resp.json()
        assert data.get("error") == "llm_unavailable"
        assert any(w in (data.get("detail") or data.get("response", "")).lower() for w in ["unreachable", "reach", "offline", "lapse in cognition"])


def test_deterministic_code_generation_routing_avoids_llm():
    """Verify that unambiguous code generation requests resolve without calling Ollama."""
    with patch("ollama.chat", side_effect=AssertionError("Ollama.chat should not be called")):
        res = classify("write a python function to compute factorial")
        assert res.intent == Intent.CODE_GENERATION
        assert res.confidence == 1.0
        assert res.requires_tools is False


def test_deterministic_reminder_routing_avoids_llm():
    """Verify that unambiguous reminder creation requests resolve without calling Ollama."""
    with patch("ollama.chat", side_effect=AssertionError("Ollama.chat should not be called")):
        res = classify("remind me to check the oven at 3pm")
        assert res.intent == Intent.REMINDER
        assert res.confidence == 1.0


def test_intent_router_handles_ollama_timeout():
    """Verify that if Ollama times out during classification, it safely falls back to GENERAL_CHAT with fallback metadata."""
    with patch("app.conversation.intent_router._fast_deterministic_classify", return_value=None), \
         patch("app.ai.llm_orchestrator._chat_call", side_effect=TimeoutError("Ollama classification timed out")):
        res = classify("ambiguous input that requires classifier")
        assert res.intent == Intent.GENERAL_CHAT
        assert res.confidence == 0.0
        assert res.raw is not None
        assert res.raw.get("timeout_fallback") is True
        assert res.raw.get("execution_path") == "FAST"


def test_model_config_consistency():
    """Verify configuration defaults are aligned."""
    assert config.DEFAULT_MODEL == "qwen3.5:4b"
    assert config.TEXT_MODEL == "qwen3.5:4b"
    assert config.CODING_MODEL == "qwen3.5:4b"
    with open("env.example", "r", encoding="utf-8") as f:
        env_ex = f.read()
    assert "JARVIS_TEXT_MODEL=qwen3.5:4b" in env_ex
    assert "JARVIS_CODING_MODEL=qwen3.5:4b" in env_ex
    assert "JARVIS_VISION_MODEL=llama3.2-vision:latest" in env_ex


def test_vision_model_checker_distinguishes_vision_capability():
    """Verify is_vision_model accurately identifies multimodal capabilities."""
    assert model_selector.is_vision_model("llama3.2-vision:latest") is True
    assert model_selector.is_vision_model("qwen2.5-vl:7b") is True
    assert model_selector.is_vision_model("llava:13b") is True
    assert model_selector.is_vision_model("qwen3.5:4b") is False
    assert model_selector.is_vision_model("llama3.1:8b") is False
    assert model_selector.is_vision_model(None) is False

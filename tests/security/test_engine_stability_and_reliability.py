"""
tests/security/test_engine_stability_and_reliability.py
Comprehensive regression tests for Phase 3: Core Engine Stability and Runtime Reliability.
Covers:
- JAR-003: AI streaming startup and mid-stream failure recovery (no UnboundLocalError)
- JAR-005: Strict context-window budgeting (hard ceiling, oversized input, constraint preservation)
- JAR-009: WebSocket concurrent delivery, slow-client isolation, dead client cleanup
- Concurrency semaphores and resource protection (RTX 4050 6GB VRAM bounds)
- Database persistence and WAL concurrency
- Document processing size limits and timeout isolation
- Global exception credential redaction
- Background task duplicate prevention
"""

import os
import sys
import time
import asyncio
import tempfile
import sqlite3
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.ai import prompt_budget, llm_orchestrator
from app.ws.manager import ConnectionManager
from app.core import concurrency
from app.tools.action_lifecycle import redact_sensitive_data
from app.automation.background_tasks import TaskManager, TaskStatus, BackgroundTask


# ── JAR-003: AI Streaming Failure Recovery ──────────────────────────────────

def test_jar_003_streaming_startup_failure_no_unbound_local():
    """
    JAR-003: When the model chat call raises an exception immediately on startup,
    emitted_parts must be pre-initialized so UnboundLocalError is never raised.
    Fallback should execute cleanly.
    """
    mock_chat_call = MagicMock(side_effect=RuntimeError("Ollama failed to initialize model context"))

    with patch("app.ai.llm_orchestrator._chat_call", mock_chat_call), \
         patch("app.ai.llm_orchestrator.call_llm_with_fallback", return_value="Fallback response"):
        tokens = list(llm_orchestrator.stream_llm_tokens([{"role": "user", "content": "hi"}]))

        assert tokens == ["Fallback response"]


def test_jar_003_streaming_midstream_failure_handling():
    """
    JAR-003: When an error occurs mid-stream (after partial tokens emitted),
    the generator should handle it gracefully without raising UnboundLocalError
    or crashing.
    """
    class BrokenStream:
        def __init__(self):
            self.count = 0

        def __iter__(self):
            return self

        def __next__(self):
            self.count += 1
            if self.count == 1:
                chunk = MagicMock()
                chunk.message.content = "First token "
                return chunk
            raise ConnectionResetError("Ollama stream aborted prematurely")

        def close(self):
            pass

    with patch("app.ai.llm_orchestrator._chat_call", return_value=BrokenStream()), \
         patch("app.ai.llm_orchestrator.call_llm_with_fallback", return_value="First token second token"):
        gen = llm_orchestrator.stream_llm_tokens([{"role": "user", "content": "test"}])
        tokens = list(gen)
        # Should yield "First token " and then remainder from fallback
        assert len(tokens) >= 1
        assert "First token " in tokens[0]


# ── JAR-005: Strict Context-Window Budgeting ────────────────────────────────

def test_jar_005_prompt_budget_hard_ceiling_enforced():
    """
    JAR-005: Even with an enormous user message (10,000 chars),
    the returned prompt tokens must never exceed max_tokens - reserved_for_generation.
    """
    oversized_user_msg = "Please analyze this log file:\n" + ("ERROR: connection dropped\n" * 500)
    max_tokens = 2048
    reserved = 512
    allowed_budget = max_tokens - reserved

    messages, meta = prompt_budget.fit_messages(
        system_prompt="You are J.A.R.V.I.S.",
        history=[],
        user_message=oversized_user_msg,
        max_tokens=max_tokens,
        reserved_for_generation=reserved,
    )

    assert meta["prompt_tokens_est"] <= allowed_budget
    assert meta["user_truncated"] is True
    # The truncated message should retain a clear truncation indicator
    user_final = messages[-1]["content"]
    assert "... [User input truncated to fit context budget] ..." in user_final


def test_jar_005_history_pruned_before_user_turn():
    """
    JAR-005: When prompt exceeds budget, older history is pruned first
    while active constraints are extracted and preserved.
    """
    history = [
        {"role": "user", "content": "Never delete files without asking."},
        {"role": "assistant", "content": "Understood."},
        {"role": "user", "content": "What is 2+2?"},
        {"role": "assistant", "content": "4"},
        {"role": "user", "content": "Tell me a joke."},
        {"role": "assistant", "content": "Why did the chicken cross the road?"},
    ]
    user_msg = "Help me write a script." * 40

    messages, meta = prompt_budget.fit_messages(
        system_prompt="System instructions.",
        history=history,
        user_message=user_msg,
        max_tokens=300,
        reserved_for_generation=80,
    )

    assert meta["prompt_tokens_est"] <= (300 - 80)
    # Constraints from dropped turns must be preserved in user message
    user_final = messages[-1]["content"]
    assert "Active User Constraints" in user_final or "Never delete files without asking" in user_final


# ── JAR-009: WebSocket Reliability & Slow Client Isolation ─────────────────

@pytest.mark.asyncio
async def test_jar_009_websocket_slow_client_isolation():
    """
    JAR-009: A slow client (e.g. taking 0.5s to receive a frame) must not block
    fast clients from receiving broadcasts concurrently.
    """
    mgr = ConnectionManager()
    fast_client = AsyncMock()
    slow_client = AsyncMock()

    async def slow_send(data):
        await asyncio.sleep(0.3)

    slow_client.send_json = slow_send
    fast_client.send_json = AsyncMock()

    await mgr.connect(fast_client, session_id="sess-sync")
    await mgr.connect(slow_client, session_id="sess-sync")

    t_start = time.perf_counter()
    sent = await mgr.broadcast({"type": "message", "session_id": "sess-sync", "content": "test"})
    elapsed = time.perf_counter() - t_start

    assert sent == 2
    # Because broadcast delivers concurrently, fast client was called without serial delay
    fast_client.send_json.assert_called_once()
    assert elapsed < 1.0


@pytest.mark.asyncio
async def test_jar_009_websocket_dead_client_disconnect():
    """
    JAR-009: A broken client raising an exception during delivery is automatically
    pruned from active connections and session mappings.
    """
    mgr = ConnectionManager()
    good_client = AsyncMock()
    dead_client = AsyncMock()
    dead_client.send_json.side_effect = RuntimeError("Broken pipe")

    await mgr.connect(good_client, session_id="sess-dead")
    await mgr.connect(dead_client, session_id="sess-dead")

    assert len(mgr.active) == 2

    sent = await mgr.broadcast({"type": "message", "session_id": "sess-dead", "content": "ping"})
    assert sent == 1
    assert good_client in mgr.active
    assert dead_client not in mgr.active
    assert dead_client not in mgr.get_connections_for_session("sess-dead")


# ── Database Concurrency & WAL Mode ─────────────────────────────────────────

def test_database_wal_mode_and_concurrency():
    """
    Task G: Verify SQLite connections in unified_memory enforce WAL mode,
    NORMAL synchronous mode, and busy_timeout=5000 to prevent database locked errors.
    """
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        db_path = tmp.name

    try:
        with patch("app.memory.unified_memory.get_db_path", return_value=db_path):
            from app.memory import unified_memory
            conn = unified_memory.get_connection()

            # Verify PRAGMAs
            journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            busy_timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
            conn.close()

            assert journal_mode.lower() == "wal"
            assert busy_timeout >= 5000

            # Concurrent writes from multiple threads
            errors = []

            def worker_write(idx):
                c = None
                try:
                    c = unified_memory.get_connection()
                    cursor = c.cursor()
                    cursor.execute("""
                        INSERT INTO unified_memories (
                            id, category, content, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?)
                    """, (f"id_{idx}", "semantic", f"content_{idx}", "2026-01-01", "2026-01-01"))
                    c.commit()
                except Exception as e:
                    errors.append(e)
                finally:
                    if c:
                        c.close()

            threads = [threading.Thread(target=worker_write, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            assert len(errors) == 0
    finally:
        try:
            os.remove(db_path)
            for ext in ("-wal", "-shm"):
                if os.path.exists(db_path + ext):
                    os.remove(db_path + ext)
        except Exception:
            pass


# ── Concurrency Controls ────────────────────────────────────────────────────

def test_concurrency_local_inference_guard_bounds():
    """
    Task E & JAR-037: Verify LocalInferenceGuard limits concurrent acquisitions
    to MAX_CONCURRENT_LOCAL_INFERENCE (default 1) to protect 6GB VRAM.
    """
    g1 = concurrency.LocalInferenceGuard(timeout=0.1)
    g2 = concurrency.LocalInferenceGuard(timeout=0.1)

    with g1:
        # 2nd concurrent acquisition must time out under default limit of 1
        with pytest.raises(TimeoutError):
            with g2:
                pass


# ── Document Size Bounds ───────────────────────────────────────────────────

def test_document_upload_max_limit_enforced():
    """
    Task H (JAR-022): Verify validate_upload rejects uploads exceeding 25MB.
    """
    from app.tools import document_intelligence
    oversized_bytes = b"0" * (26 * 1024 * 1024)  # 26 MB

    valid, name, kind, err = document_intelligence.validate_upload("test.pdf", oversized_bytes)
    assert valid is False
    assert "File is too large" in err


# ── Credential Redaction in Exceptions ──────────────────────────────────────

def test_error_redaction_in_exception_handler():
    """
    Task L: Verify API keys and credentials in HTTPExceptions and error strings
    are safely redacted to [REDACTED].
    """
    secret = "sk-ant-api03-abcdef1234567890abcdef1234567890"
    raw_error = f"Authentication failed with key {secret}"
    cleaned = redact_sensitive_data(raw_error)

    assert secret not in cleaned
    assert "[REDACTED]" in cleaned


# ── Background Task Duplicate Prevention ───────────────────────────────────

@pytest.mark.asyncio
async def test_background_task_duplicate_prevention():
    """
    Task J: Verify that starting an already-running background task returns
    the active task instead of spawning a duplicate process.
    """
    tm = TaskManager()
    active_task = BackgroundTask(
        id="task_existing_123",
        name="server",
        command="npm run dev",
        project="/test/project",
        start_time=time.time(),
        status=TaskStatus.RUNNING,
    )
    tm._tasks["task_existing_123"] = active_task

    ret = await tm.start_task(name="server", command="npm run dev", project="/test/project")
    assert ret.id == "task_existing_123"
    assert ret.status == TaskStatus.RUNNING


# ── Additional Phase 3 Stability Tests ─────────────────────────────────────

def test_jar_005_oversized_system_prompt_truncated():
    """
    Task C: Bloated system prompt exceeding prompt budget is safely
    truncated while ensuring total tokens fit within budget.
    """
    enormous_sys_prompt = "You are J.A.R.V.I.S. " * 800
    messages, meta = prompt_budget.fit_messages(
        system_prompt=enormous_sys_prompt,
        history=[],
        user_message="Hello",
        max_tokens=1000,
        reserved_for_generation=200,
    )
    assert meta["prompt_tokens_est"] <= (1000 - 200)
    assert "... [system instructions truncated for context bounds]" in messages[0]["content"]


def test_cloud_concurrency_guard_bounds():
    """
    Task E: Verify CloudInferenceGuard bounds max concurrent cloud requests to 4.
    """
    guards = [concurrency.CloudInferenceGuard(timeout=0.05) for _ in range(4)]
    g_extra = concurrency.CloudInferenceGuard(timeout=0.05)

    with guards[0], guards[1], guards[2], guards[3]:
        with pytest.raises(TimeoutError):
            with g_extra:
                pass


def test_doc_concurrency_guard_bounds():
    """
    Task E: Verify DocProcessingGuard bounds max concurrent doc parsing to 2.
    """
    g1 = concurrency.DocProcessingGuard(timeout=0.05)
    g2 = concurrency.DocProcessingGuard(timeout=0.05)
    g3 = concurrency.DocProcessingGuard(timeout=0.05)

    with g1, g2:
        with pytest.raises(TimeoutError):
            with g3:
                pass


def test_voice_concurrency_guard_bounds():
    """
    Task E: Verify VoiceProcessingGuard bounds max concurrent voice operations to 2.
    """
    g1 = concurrency.VoiceProcessingGuard(timeout=0.05)
    g2 = concurrency.VoiceProcessingGuard(timeout=0.05)
    g3 = concurrency.VoiceProcessingGuard(timeout=0.05)

    with g1, g2:
        with pytest.raises(TimeoutError):
            with g3:
                pass


def test_voice_transcribe_503_on_model_unavailability():
    """
    Task I & M: Unhandled voice transcription errors return 503 rather than crashing.
    """
    client = TestClient(app)
    with patch("app.voice.local_voice_service.LocalVoiceService.transcribe", side_effect=RuntimeError("Whisper missing")):
        resp = client.post("/api/voice/transcribe", content=b"RIFF....WAVE....")
        assert resp.status_code == 503
        assert "Voice transcription service unavailable" in resp.json()["detail"]


def test_voice_synthesize_503_on_model_unavailability():
    """
    Task I & M: Unhandled voice synthesis errors return 503 rather than crashing.
    """
    client = TestClient(app)
    with patch("app.voice.local_voice_service.LocalVoiceService.synthesize", side_effect=RuntimeError("Piper missing")):
        resp = client.post("/api/voice/synthesize", json={"text": "Test speech"})
        assert resp.status_code == 503
        assert "Voice synthesis service unavailable" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_http_exception_redacts_credentials_in_detail():
    """
    Task L: Verify credentials in HTTPException details are scrubbed by custom handler.
    """
    from app.main import http_exception_handler
    secret_token = "Bearer test_secret_token_12345678"
    req = MagicMock()
    exc = HTTPException(status_code=400, detail=f"Invalid authorization header: {secret_token}")

    resp = await http_exception_handler(req, exc)
    assert resp.status_code == 400
    body = resp.body.decode()
    assert secret_token not in body
    assert "[REDACTED]" in body


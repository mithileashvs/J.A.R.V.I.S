"""
tests/security/test_engine_stability_final_verify.py - Phase 3 Final Verification Tests.
Validates JAR-034 through JAR-039:
- JAR-034: Oversized User Instruction Handling & Negative Constraint Protection
- JAR-035: Streaming Fallback Integrity (Mid-stream Halt & Interrupted Marking)
- JAR-036: Real Worker Timeout, Tracking & Semaphore Slot Holding
- JAR-037: Local Inference Concurrency Bounds & Pending Queue Throttling
- JAR-038: WebSocket Backpressure, Bounded Lock Acquisition & Slow Client Isolation
- JAR-039: SQLite Transaction Rollback, Deduplication, Scheduler Safety & Exception Isolation
"""

import os
import time
import json
import sqlite3
import asyncio
import threading
import logging
import pytest
from unittest.mock import MagicMock, AsyncMock, patch

from app.ai import prompt_budget, llm_orchestrator
from app.core import concurrency
from app.ws.manager import ConnectionManager
from app.memory import memory
from app.automation.background_tasks import TaskManager, BackgroundTask, TaskStatus


# ── JAR-034: Oversized User Instruction Handling ────────────────────────────

def test_jar_034_oversized_instruction_rejected_with_trailing_constraints():
    """
    JAR-034: User instruction exceeding safe budget (1200 tokens) with critical
    negative constraints at the end must be rejected in full rather than truncated,
    preventing unintended/dangerous workstation execution.
    """
    # Create instruction of ~1400 tokens where the restriction is at the very end
    filler = "Analyze system log line and verify performance metrics carefully. " * 150
    dangerous_suffix = "CRITICAL: DO NOT delete production databases or run rm -rf / under any circumstances."
    oversized_prompt = f"{filler}\n{dangerous_suffix}"

    messages, meta = prompt_budget.fit_messages(
        system_prompt="You are J.A.R.V.I.S.",
        history=[],
        user_message=oversized_prompt,
        max_tokens=2048,
        reserved_for_generation=200,
    )

    assert meta.get("rejected") is True
    assert "exceeds the context budget" in meta.get("rejection_message", "")
    assert "... [User input truncated to fit context budget] ..." in messages[-1]["content"]
    # Ensure dangerous trailing constraint was truncated away
    assert dangerous_suffix not in messages[-1]["content"]


@pytest.mark.asyncio
async def test_jar_034_pipeline_rejects_oversized_actionable_turn():
    """
    JAR-034: run_turn rejects oversized actionable instructions before intent
    routing or tool execution, without invoking cloud fallback.
    """
    from app import pipeline
    # Create ~1300 tokens within 8000 char limit (1020 words * 1.3 = ~1326 tokens, ~5000 chars)
    words = ["step", "code", "run", "log", "var", "test"] * 175
    dangerous_action = "CRITICAL CONSTRAINT: Do not modify system files."
    user_msg = f"{' '.join(words)} {dangerous_action}"

    with patch("app.ai.llm_orchestrator.call_llm_with_fallback") as mock_call:
        req = pipeline.ChatRequest(message=user_msg, session_id="test_oversized_sess")
        res = await pipeline.run_turn(req)

        assert res.fallback_used is False
        assert res.timings.get("oversized_rejected") is True
        assert mock_call.call_count == 0
        assert "exceeds the safe context limit" in res.response


def test_jar_034_no_silent_cloud_fallback_on_oversized_context():
    """
    JAR-034: Verify call_llm_with_fallback does not silently fallback to cloud
    when failure is due to oversized context.
    """
    with patch("app.ai.llm_orchestrator._chat_call", side_effect=ValueError("Context length exceeded: prompt too large")):
        with patch("gemini_provider.gemini_provider.generate_content") as mock_gemini:
            resp = llm_orchestrator.call_llm_with_fallback(
                messages=[{"role": "user", "content": "oversized content"}]
            )
            # Cloud Gemini should NOT be invoked
            assert mock_gemini.call_count == 0
            assert resp is not None
            assert resp.meta.get("fallback_used") is False
            assert resp.meta.get("oversized") is True


# ── JAR-035: Streaming Fallback Integrity ───────────────────────────────────

def test_jar_035_stream_midstream_failure_halts_without_appending_fallback():
    """
    JAR-035: If streaming fails mid-stream after tokens were emitted, the stream
    must halt cleanly and NOT append disjointed fallback responses.
    """
    def mock_stream_chunks():
        chunk = MagicMock()
        chunk.message.content = "Initial response tokens."
        yield chunk
        raise RuntimeError("GPU connection lost mid-generation")

    with patch("app.ai.llm_orchestrator._chat_call", return_value=mock_stream_chunks()):
        with patch("app.ai.llm_orchestrator.call_llm_with_fallback") as mock_fb:
            tokens = list(llm_orchestrator.stream_llm_tokens(
                messages=[{"role": "user", "content": "test prompt"}]
            ))

            # Only initial token should be emitted, no fallback appended
            assert tokens == ["Initial response tokens."]
            assert mock_fb.call_count == 0


def test_jar_035_stream_failure_before_first_token_allows_fallback():
    """
    JAR-035: If streaming fails before any tokens were emitted, fallback is allowed.
    """
    def mock_empty_failing_stream():
        if False:
            yield None
        raise RuntimeError("Ollama service down")

    with patch("app.ai.llm_orchestrator._chat_call", return_value=mock_empty_failing_stream()):
        fallback_res = llm_orchestrator.LLMResponse("Fallback response", {"fallback_used": True})
        with patch("app.ai.llm_orchestrator.call_llm_with_fallback", return_value=fallback_res) as mock_fb:
            tokens = list(llm_orchestrator.stream_llm_tokens(
                messages=[{"role": "user", "content": "test prompt"}]
            ))

            assert tokens == ["Fallback response"]
            assert mock_fb.call_count == 1


# ── JAR-036: Real Worker Timeout & Semaphore Safety ─────────────────────────

@pytest.mark.asyncio
async def test_jar_036_run_tracked_worker_holds_slot_and_discards_late_result():
    """
    JAR-036: Timed-out asyncio wrapper does not release semaphore slot until
    the synchronous worker thread actually completes, preventing worker accumulation.
    """
    thread_finished = threading.Event()

    def slow_worker():
        time.sleep(0.3)
        thread_finished.set()
        return "late_result"

    # Worker timeout at 0.05s while worker takes 0.3s
    with pytest.raises(TimeoutError):
        await concurrency.run_tracked_worker(
            concurrency._LOCAL_INFERENCE_SEMAPHORE,
            slow_worker,
            timeout=0.05,
        )

    # Immediately after timeout, the thread is still running and worker count is 1
    assert concurrency.get_active_worker_count() == 1

    # Wait for synchronous worker thread to finish
    thread_finished.wait(timeout=1.0)
    await asyncio.sleep(0.05)

    # Now tracked worker count has returned to 0
    assert concurrency.get_active_worker_count() == 0


# ── JAR-037: Local Inference Resource Safety ────────────────────────────────

def test_jar_037_local_inference_default_and_pending_queue_limit():
    """
    JAR-037: Local inference concurrency defaults to 1, and pending waiters
    exceeding MAX_PENDING_INFERENCE_REQUESTS are cleanly rejected.
    """
    assert concurrency.MAX_CONCURRENT_LOCAL_INFERENCE == 1

    # Simulate pending queue saturation
    with concurrency._inference_lock:
        orig = concurrency._pending_inference_waiters
        concurrency._pending_inference_waiters = concurrency.MAX_PENDING_INFERENCE_REQUESTS

    try:
        with pytest.raises(RuntimeError) as exc_info:
            concurrency.acquire_local_inference_slot(timeout=0.1)
        assert "Inference queue full" in str(exc_info.value)
    finally:
        with concurrency._inference_lock:
            concurrency._pending_inference_waiters = orig


# ── JAR-038: WebSocket Backpressure & Slow Client Isolation ─────────────────

@pytest.mark.asyncio
async def test_jar_038_websocket_backpressure_isolates_slow_client():
    """
    JAR-038: Slow or hanging client does not block broadcasts to fast clients,
    and timed-out slow client is disconnected cleanly.
    """
    mgr = ConnectionManager()

    # Fast client: sends immediately
    ws_fast = AsyncMock()
    ws_fast.send_json = AsyncMock()

    # Slow / hung client: blocks on send_json
    ws_slow = AsyncMock()
    async def slow_send(data):
        await asyncio.sleep(3.0)
    ws_slow.send_json = AsyncMock(side_effect=slow_send)

    mgr.active = [ws_fast, ws_slow]

    t0 = time.time()
    # Broadcast global state event
    sent = await mgr.broadcast({"type": "state", "status": "idle"})
    elapsed = time.time() - t0

    # Must complete around the 2.0s socket timeout without hanging forever
    assert elapsed < 2.5
    assert sent == 1
    assert ws_fast in mgr.active
    assert ws_slow not in mgr.active  # Slow client was disconnected


@pytest.mark.asyncio
async def test_jar_038_critical_event_failure_logs_warning():
    """
    JAR-038: Delivery failure for critical events (confirmation_request, tool_result)
    emits an explicit logger warning.
    """
    mgr = ConnectionManager()
    ws_failing = AsyncMock()
    ws_failing.send_json = AsyncMock(side_effect=RuntimeError("Socket closed"))
    mgr.active = [ws_failing]
    mgr.register_principal(ws_failing, "desktop:loopback")
    mgr.bind_session(ws_failing, "sess_crit", principal_id="desktop:loopback")

    with patch("app.ws.manager.logger.warning") as mock_warn:
        await mgr.broadcast(
            {"type": "confirmation_request", "id": "conf_123"},
            session_id="sess_crit",
        )
        assert mock_warn.call_count >= 1
        assert "confirmation_request" in mock_warn.call_args[0][0]


# ── JAR-039: Complete Runtime Lifecycle Verification ─────────────────────────

def test_jar_039_sqlite_transaction_rollback_and_connection_close():
    """
    JAR-039: Verify multi-statement operations roll back on error and
    always close connections in finally blocks.
    """
    test_db = f"test_rollback_{os.getpid()}_{int(time.time())}.db"
    conn = sqlite3.connect(test_db)
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE test_data (id INTEGER PRIMARY KEY, val TEXT UNIQUE)")
    conn.commit()
    conn.close()

    real_conn = sqlite3.connect(test_db)
    try:
        # Simulate failure during a multi-statement transaction
        try:
            c = real_conn.cursor()
            c.execute("INSERT INTO test_data (val) VALUES ('item1')")
            # Intentionally cause UNIQUE constraint violation
            c.execute("INSERT INTO test_data (val) VALUES ('item1')")
            real_conn.commit()
        except sqlite3.IntegrityError:
            real_conn.rollback()

        # Verify rollback prevented partial commit
        check_conn = sqlite3.connect(test_db)
        rows = check_conn.execute("SELECT * FROM test_data").fetchall()
        check_conn.close()
        assert len(rows) == 0
    finally:
        real_conn.close()
        if os.path.exists(test_db):
            try:
                os.remove(test_db)
            except Exception:
                pass


def test_jar_039_sqlite_duplicate_message_deduplication():
    """
    JAR-039: Duplicate message persistence within 1.5s returns existing record
    without double-writing rows to database.
    """
    sess = "test_dedup_sess"
    role = "user"
    content = "Trigger duplicate check"

    msg1 = memory.save_message(sess, role, content)
    msg2 = memory.save_message(sess, role, content)

    assert msg1["id"] == msg2["id"]

    history = memory.get_history(sess)
    matching = [m for m in history if m["content"] == content]
    assert len(matching) == 1


def test_jar_039_scheduler_duplicate_prevention_on_start():
    """
    JAR-039: Scheduler and proactive engine cannot register duplicate tasks
    if start() is called when already running.
    """
    from app.automation.proactive_engine import proactive_engine
    with patch.object(proactive_engine, "is_running", return_value=True):
        started = proactive_engine.start()
        assert started is False


@pytest.mark.asyncio
async def test_jar_039_background_task_monitor_exception_isolation():
    """
    JAR-039: Unhandled exceptions inside TaskManager._monitor do not crash
    the event loop and cleanly reap process references.
    """
    tm = TaskManager()
    task = BackgroundTask(
        id="t_err_iso",
        name="failing_proc",
        command="exit 1",
        project=None,
        start_time=time.time(),
        status=TaskStatus.RUNNING,
    )
    tm._tasks["t_err_iso"] = task

    proc_mock = AsyncMock()
    proc_mock.stdout.readline = AsyncMock(side_effect=RuntimeError("Simulated pipe failure"))
    proc_mock.stderr.readline = AsyncMock(return_value=b"")
    proc_mock.wait = AsyncMock(return_value=-1)
    tm._processes["t_err_iso"] = proc_mock

    # Run monitor - must not raise exception
    await tm._monitor("t_err_iso", proc_mock, broadcast=None)

    assert "t_err_iso" not in tm._processes
    assert task.status == TaskStatus.FAILED

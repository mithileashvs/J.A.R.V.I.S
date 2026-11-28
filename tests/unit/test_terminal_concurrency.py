import asyncio
import time
from unittest.mock import patch
import pytest

from app.tools import terminal_tools
from app.tools.terminal_tools import CommandResult, get_result_since, reset_last_result, get_last_result
from app.pipeline import run_turn, ChatRequest
from app.core.session_context import clear_pending_multi_clause


@pytest.mark.asyncio
async def test_concurrent_requests_success_and_failure_isolated():
    """Request A succeeds while Request B fails concurrently. Neither sees the other's result."""
    t_start_a = time.monotonic()
    t_start_b = time.monotonic()

    async def task_a():
        terminal_tools.reset_last_result()
        await asyncio.sleep(0.01)
        res_a = CommandResult("echo ok", 0, "ok\n", "", 0.05)
        terminal_tools._record_result(res_a)
        await asyncio.sleep(0.05)
        # Check A's result
        since_a = terminal_tools.get_result_since(t_start_a)
        last_a = terminal_tools.get_last_result()
        assert since_a is not None and since_a.command == "echo ok" and since_a.exit_code == 0
        assert last_a is not None and last_a.command == "echo ok" and last_a.exit_code == 0

    async def task_b():
        terminal_tools.reset_last_result()
        await asyncio.sleep(0.02)
        res_b = CommandResult("pytest failing", 1, "", "FAILED\n", 0.05)
        terminal_tools._record_result(res_b)
        await asyncio.sleep(0.05)
        # Check B's result
        since_b = terminal_tools.get_result_since(t_start_b)
        last_b = terminal_tools.get_last_result()
        assert since_b is not None and since_b.command == "pytest failing" and since_b.exit_code == 1
        assert last_b is not None and last_b.command == "pytest failing" and last_b.exit_code == 1

    await asyncio.gather(task_a(), task_b())


@pytest.mark.asyncio
async def test_concurrent_requests_failure_and_success_inverted():
    """Request A fails while Request B succeeds concurrently."""
    t_start = time.monotonic()

    async def task_a():
        terminal_tools.reset_last_result()
        await asyncio.sleep(0.01)
        terminal_tools._record_result(CommandResult("missing_cmd", 127, "", "not found\n", 0.05))
        await asyncio.sleep(0.04)
        r = terminal_tools.get_result_since(t_start)
        assert r is not None and r.exit_code == 127

    async def task_b():
        terminal_tools.reset_last_result()
        await asyncio.sleep(0.02)
        terminal_tools._record_result(CommandResult("git status", 0, "clean\n", "", 0.05))
        await asyncio.sleep(0.04)
        r = terminal_tools.get_result_since(t_start)
        assert r is not None and r.exit_code == 0

    await asyncio.gather(task_a(), task_b())


@pytest.mark.asyncio
async def test_non_terminal_llm_step_overlaps_with_failed_command():
    """A non-terminal LLM step in Request A must not see Request B's failed command result."""
    session_a = "sess_concurrent_llm_a"
    clear_pending_multi_clause(session_a)

    req_a = ChatRequest(
        message="run git status and then explain what git status means",
        session_id=session_a,
    )

    step_idx_a = 0

    async def fake_handler_a(routed, intent_res, clause, sid, memory_context=None):
        nonlocal step_idx_a
        step_idx_a += 1
        if step_idx_a == 1:
            terminal_tools._record_result(CommandResult("git status", 0, "clean", "", 0.05))
            return "clean"
        # Step 2: non-terminal step that takes some time
        await asyncio.sleep(0.06)
        return "git status shows the state of the working directory"

    async def concurrent_failing_task():
        # Wait until Step 2 is in progress, then fire a failing command in task B
        await asyncio.sleep(0.03)
        terminal_tools._record_result(CommandResult("failing_cmd", 1, "", "critical error", 0.05))

    with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler_a), \
         patch("app.pipeline.ask_ollama", return_value="git status shows the state of the working directory"):
        res_a, _ = await asyncio.gather(run_turn(req_a), concurrent_failing_task())
        assert res_a.intent == "MULTI_CLAUSE"
        assert "All 2 steps completed successfully:" in res_a.response
        assert res_a.timings["plan_steps"][0]["status"] == "completed"
        assert res_a.timings["plan_steps"][1]["status"] == "completed"


@pytest.mark.asyncio
async def test_concurrent_reset_does_not_clear_other_request():
    """One request calling reset_last_result() does not clear an in-flight request's result."""
    t_start = time.monotonic()

    async def task_a():
        terminal_tools.reset_last_result()
        await asyncio.sleep(0.01)
        terminal_tools._record_result(CommandResult("task_a_cmd", 0, "ok", "", 0.05))
        # Wait while Task B resets
        await asyncio.sleep(0.04)
        r = terminal_tools.get_result_since(t_start)
        assert r is not None and r.command == "task_a_cmd"

    async def task_b():
        await asyncio.sleep(0.02)
        # Task B resets its own result
        terminal_tools.reset_last_result()
        r = terminal_tools.get_result_since(t_start)
        assert r is None

    await asyncio.gather(task_a(), task_b())


@pytest.mark.asyncio
async def test_blocked_and_denied_command_isolated_per_task():
    """A blocked/denied sensitive-path command in Task A is recorded only in Task A's context."""
    t_start = time.monotonic()

    async def task_a():
        terminal_tools.reset_last_result()
        # Execute sensitive file access (blocked path)
        res = await terminal_tools.run_command("cat .env", allow_sensitive=False)
        assert res.exit_code == 1
        assert "Access denied" in res.stderr
        since_a = terminal_tools.get_result_since(t_start)
        assert since_a is not None and since_a.exit_code == 1

    async def task_b():
        terminal_tools.reset_last_result()
        await asyncio.sleep(0.01)
        res = CommandResult("safe_cmd", 0, "safe", "", 0.02)
        terminal_tools._record_result(res)
        since_b = terminal_tools.get_result_since(t_start)
        assert since_b is not None and since_b.exit_code == 0

    await asyncio.gather(task_a(), task_b())


@pytest.mark.asyncio
async def test_timeout_result_path_isolated_per_task():
    """Timeout result in Task A does not leak to Task B."""
    t_start = time.monotonic()

    async def task_a():
        terminal_tools.reset_last_result()
        timeout_res = CommandResult("sleep 60", None, "", "", 30.0, timed_out=True)
        terminal_tools._record_result(timeout_res)
        since_a = terminal_tools.get_result_since(t_start)
        assert since_a is not None and since_a.timed_out is True

    async def task_b():
        terminal_tools.reset_last_result()
        normal_res = CommandResult("echo fast", 0, "fast", "", 0.01, timed_out=False)
        terminal_tools._record_result(normal_res)
        since_b = terminal_tools.get_result_since(t_start)
        assert since_b is not None and since_b.timed_out is False

    await asyncio.gather(task_a(), task_b())


@pytest.mark.asyncio
async def test_full_pipeline_concurrent_multiclause_isolation():
    """Two full multi-clause pipeline requests executed concurrently maintain absolute isolation."""
    session_a = "sess_full_concurrent_a"
    session_b = "sess_full_concurrent_b"
    clear_pending_multi_clause(session_a)
    clear_pending_multi_clause(session_b)

    req_a = ChatRequest(message="run git status and then list files", session_id=session_a)
    req_b = ChatRequest(message="run pytest and then check git log", session_id=session_b)

    step_b_count = 0

    async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
        nonlocal step_b_count
        if sid == session_a:
            # Session A steps both succeed cleanly
            await asyncio.sleep(0.02)
            terminal_tools._record_result(CommandResult("git status", 0, "clean", "", 0.02))
            return "all clean"
        else:
            # Session B step 1 fails
            step_b_count += 1
            if step_b_count == 1:
                await asyncio.sleep(0.01)
                terminal_tools._record_result(CommandResult("pytest", 1, "", "FAILED", 0.01))
                return "could not run tests: failed with exit code 1"
            return "ok"

    with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler), \
         patch("app.pipeline.ask_ollama", return_value="explanation"):
        res_a, res_b = await asyncio.gather(run_turn(req_a), run_turn(req_b))

        # Session A must be completely completed
        assert res_a.intent == "MULTI_CLAUSE"
        assert "All 2 steps completed successfully:" in res_a.response
        assert res_a.timings["plan_steps"][0]["status"] == "completed"
        assert res_a.timings["plan_steps"][1]["status"] == "completed"

        # Session B must be failed at step 1
        assert res_b.intent == "MULTI_CLAUSE"
        assert "0 of 2 done — failed at step 1" in res_b.response
        assert res_b.timings["plan_steps"][0]["status"] == "failed"

"""
tests/unit/test_multiclause_stale_state_regression.py - Regression tests for multi-clause execution state management.

Pins:
1. Failed command followed by successful command.
2. Successful command followed by failed command.
3. A command that never executes (inherits no previous result).
4. Mocked execution with no terminal result (does not consume stale global state).
5. Approval pause and resume.
6. Midway failure stops execution honestly.
7. Constraint violation blocks execution before step runs.
8. Multiple commands in one request each track their own result.
"""

import pytest
import time
from unittest.mock import patch
from app.pipeline import run_turn, ChatRequest
from app.core.session_context import clear_pending_multi_clause, get_pending_multi_clause
import app.tools.terminal_tools as terminal_tools
from app.tools.terminal_tools import CommandResult


@pytest.mark.asyncio
class TestMultiClauseStateManagement:
    def setup_method(self):
        terminal_tools.reset_last_result()

    def teardown_method(self):
        terminal_tools.reset_last_result()

    async def test_1_failed_command_followed_by_successful_command(self):
        """Step 1 fails; sequence halts honestly at step 1."""
        session_id = "test_mc_fail_then_succ"
        clear_pending_multi_clause(session_id)
        req = ChatRequest(message="run git status and then list files", session_id=session_id)

        call_idx = 0
        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                terminal_tools._last_result = CommandResult("git status", 1, "", "fatal: not a git repo", 0.05)
                terminal_tools._last_result_at = time.monotonic()
                return "fatal: not a git repo"
            terminal_tools._last_result = CommandResult("dir", 0, "file1.txt", "", 0.05)
            terminal_tools._last_result_at = time.monotonic()
            return "file1.txt"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "0 of 2 done — failed at step 1" in res.response
            assert call_idx == 1

    @pytest.mark.live_ollama
    async def test_2_successful_command_followed_by_failed_command(self):
        """Step 1 succeeds, step 2 fails with exit code 3."""
        session_id = "test_mc_succ_then_fail"
        clear_pending_multi_clause(session_id)
        req = ChatRequest(message="run git status and then list files", session_id=session_id)

        call_idx = 0
        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                terminal_tools._last_result = CommandResult("git status", 0, "clean", "", 0.05)
                terminal_tools._last_result_at = time.monotonic()
                return "On branch main, clean"
            terminal_tools._last_result = CommandResult("ls", 3, "", "exit code 3", 0.05)
            terminal_tools._last_result_at = time.monotonic()
            return "Directory listing exit code 3"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "1 of 2 done — failed at step 2" in res.response
            assert call_idx == 2

    @pytest.mark.live_ollama
    async def test_3_command_that_never_executes_does_not_inherit_previous_result(self):
        """A non-terminal or skipped step never inherits an earlier command's exit code."""
        session_id = "test_mc_no_inherit"
        clear_pending_multi_clause(session_id)
        # Pre-seed stale failure into terminal_tools from an unrelated prior operation
        terminal_tools._last_result = CommandResult("stale_cmd", 127, "", "command not found", 0.05)
        terminal_tools._last_result_at = time.monotonic() - 10.0  # 10s ago

        req = ChatRequest(message="run git status and then list files", session_id=session_id)

        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            return "Simulated clean in-memory response"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "All 2 steps completed successfully:" in res.response

    @pytest.mark.live_ollama
    async def test_4_mocked_execution_with_no_terminal_result(self):
        """Mocked operations with no terminal result do not consume stale global state."""
        session_id = "test_mc_mocked_clean"
        clear_pending_multi_clause(session_id)
        terminal_tools._last_result = CommandResult("old_failure", 1, "", "error", 0.05)
        terminal_tools._last_result_at = time.monotonic() - 5.0

        req = ChatRequest(message="run git status and then list files", session_id=session_id)

        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            return "Clean output"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "All 2 steps completed successfully:" in res.response

    async def test_5_approval_pause_and_resume(self):
        """Approval gates pause execution without losing state; confirm resumes."""
        session_id = "test_mc_pause_resume"
        clear_pending_multi_clause(session_id)
        req = ChatRequest(message="run git status and then run rm -rf test", session_id=session_id)

        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            if "status" in clause:
                return "On branch main"
            return "Command requires confirmation: delete files"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res_pause = await run_turn(req)
            assert res_pause.intent == "MULTI_CLAUSE"
            assert "requires confirmation" in res_pause.response
            assert "Sequence paused" in res_pause.response

            pending = get_pending_multi_clause(session_id)
            assert pending is not None
            assert pending["current_index"] == 1

            confirm_req = ChatRequest(message="confirm", session_id=session_id)
            res_resume = await run_turn(confirm_req)
            assert res_resume.intent == "MULTI_CLAUSE"
            assert "All 2 steps completed successfully:" in res_resume.response

    async def test_6_midway_failure(self):
        """Midway failure records failure reason and marks remaining as not run."""
        session_id = "test_mc_midway_fail"
        clear_pending_multi_clause(session_id)
        req = ChatRequest(message="run git status and then run pytest and then list files", session_id=session_id)

        step_count = 0
        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            nonlocal step_count
            step_count += 1
            if step_count == 1:
                return "On branch main"
            if step_count == 2:
                return "failed: 1 test failed"
            return "file1.txt"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "1 of 3 done — failed at step 2" in res.response
            assert "not run: list files" in res.response
            assert step_count == 2

    async def test_7_constraint_violation(self):
        """Constraint violation blocks sequence before executing violated step."""
        session_id = "test_mc_constraint_reg"
        clear_pending_multi_clause(session_id)
        req = ChatRequest(
            message="run git status and then delete temp.txt without deleting any files",
            session_id=session_id,
        )

        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            return "Git status ok"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "1 of 2 done — failed at step 2: Blocked by sequence-wide constraint: without deleting" in res.response
            assert res.timings["plan_steps"][0]["status"] == "completed"
            assert res.timings["plan_steps"][1]["status"] == "blocked"

    @pytest.mark.live_ollama
    async def test_8_multiple_commands_in_one_request(self):
        """Multiple genuine commands in one request each track their own exit code."""
        session_id = "test_mc_multi_cmd"
        clear_pending_multi_clause(session_id)
        req = ChatRequest(message="run git status and then list files", session_id=session_id)

        step_idx = 0
        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            nonlocal step_idx
            step_idx += 1
            if step_idx == 1:
                terminal_tools._last_result = CommandResult("git status", 0, "clean", "", 0.05)
                terminal_tools._last_result_at = time.monotonic()
                return "clean"
            terminal_tools._last_result = CommandResult("ls", 0, "file1\nfile2", "", 0.05)
            terminal_tools._last_result_at = time.monotonic()
            return "file1\nfile2"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "All 2 steps completed successfully:" in res.response
            assert step_idx == 2

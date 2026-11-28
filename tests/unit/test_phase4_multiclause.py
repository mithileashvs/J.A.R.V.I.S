"""
Unit tests for Task 7: Sequential multi-clause command execution.

Covers:
- Clause splitting without splitting inside quotes, backticks, or paths
- Extraction and enforcement of sequence-wide negative constraints
- Sequential execution across multiple tool intents
- Immediate halt on mid-way failure with honest partial-failure reporting
- Approval pause gate and resume flow
- Single-intent / conversational turns left untouched
"""

import pytest
import asyncio
from unittest.mock import AsyncMock, patch, MagicMock

from app.conversation.multi_clause import (
    split_clauses,
    extract_negative_constraints,
    violates_constraint,
    check_clause_action_verb,
    build_multi_clause_report,
)
from app.conversation.intent_router import Intent, IntentResult
from app.core.session_context import (
    session_context_store,
    set_pending_multi_clause,
    get_pending_multi_clause,
    clear_pending_multi_clause,
)
from app.pipeline import run_turn, ChatRequest, TurnResult


class TestClauseSplitting:
    def test_split_basic_connectives(self):
        text = "run git status and then list the files"
        assert split_clauses(text) == ["run git status", "list the files"]

        text2 = "open terminal, and run tests"
        assert split_clauses(text2) == ["open terminal", "run tests"]

        text3 = "build project after that deploy it"
        assert split_clauses(text3) == ["build project", "deploy it"]

        text4 = "check status then run pytest"
        assert split_clauses(text4) == ["check status", "run pytest"]

        text5 = "git status; list files"
        assert split_clauses(text5) == ["git status", "list files"]

    def test_no_splitting_inside_quotes(self):
        text = 'echo "hello and then world"; git status'
        clauses = split_clauses(text)
        assert len(clauses) == 2
        assert clauses[0] == 'echo "hello and then world"'
        assert clauses[1] == "git status"

        text_single = "python -c 'print(\"a then b\")' and then run dir"
        clauses_single = split_clauses(text_single)
        assert len(clauses_single) == 2
        assert clauses_single[0] == "python -c 'print(\"a then b\")'"
        assert clauses_single[1] == "run dir"

    def test_no_splitting_inside_backticks(self):
        text = "echo `git status and then rm` and then list files"
        clauses = split_clauses(text)
        assert len(clauses) == 2
        assert clauses[0] == "echo `git status and then rm`"
        assert clauses[1] == "list files"

    def test_no_splitting_inside_file_paths(self):
        text = "cat C:\\path\\then\\file.txt and then git status"
        clauses = split_clauses(text)
        assert len(clauses) == 2
        assert clauses[0] == "cat C:\\path\\then\\file.txt"
        assert clauses[1] == "git status"


class TestNegativeConstraints:
    def test_extract_negative_constraints(self):
        text = "run git status and then list the files without deleting any files"
        cleaned, constraints = extract_negative_constraints(text)
        assert cleaned == "run git status and then list the files"
        assert len(constraints) == 1
        assert constraints[0]["key"] == "NO_DELETE"

        text2 = "check logs and then inspect db, don't modify any files"
        cleaned2, constraints2 = extract_negative_constraints(text2)
        assert len(constraints2) == 1
        assert constraints2[0]["key"] == "NO_MODIFY_FILES"

    def test_violates_constraint(self):
        constraints = [{"key": "NO_DELETE", "description": "without deleting"}]
        violates, desc = violates_constraint("delete old_logs.txt", constraints)
        assert violates is True
        assert "without deleting" in desc

        violates_safe, _ = violates_constraint("git status", constraints)
        assert violates_safe is False

        constraints_mod = [{"key": "NO_MODIFY_FILES", "description": "don't modify any files"}]
        violates_mod, _ = violates_constraint("write to file test.py", constraints_mod)
        assert violates_mod is True


class TestMultiClauseExecutionReport:
    def test_report_success(self):
        plan_steps = [
            {"step": 1, "clause": "git status", "status": "completed"},
            {"step": 2, "clause": "list files", "status": "completed"},
        ]
        results = ["On branch main.", "Found 5 files."]
        report = build_multi_clause_report(plan_steps, None, None, results)
        assert "All 2 steps completed successfully:" in report
        assert "1. On branch main." in report
        assert "2. Found 5 files." in report

    def test_report_failure_midway(self):
        plan_steps = [
            {"step": 1, "clause": "git status", "status": "completed"},
            {"step": 2, "clause": "run pytest", "status": "failed"},
            {"step": 3, "clause": "git push", "status": "not_run"},
        ]
        report = build_multi_clause_report(plan_steps, 2, "Exit code 1", ["On branch main."])
        assert report == "1 of 3 done — failed at step 2: Exit code 1; not run: git push"


@pytest.mark.asyncio
class TestMultiClauseRunTurnIntegration:
    async def test_single_intent_unchanged(self):
        req = ChatRequest(message="What is the capital of France?", session_id="test_mc_single")
        with patch("app.pipeline.ask_ollama", return_value="Paris."):
            res = await run_turn(req)
            assert res.intent != "MULTI_CLAUSE"

    @pytest.mark.live_ollama
    async def test_multiclause_success_path(self):
        session_id = "test_mc_success"
        req = ChatRequest(message="run git status and then list files", session_id=session_id)

        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            if "git" in clause:
                return "On branch phase4-stabilize"
            return "file1.txt\nfile2.txt"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "All 2 steps completed successfully:" in res.response
            assert "1. On branch phase4-stabilize" in res.response
            assert "plan_steps" in res.timings
            assert len(res.timings["plan_steps"]) == 2
            assert res.timings["plan_steps"][0]["status"] == "completed"
            assert res.timings["plan_steps"][1]["status"] == "completed"

    async def test_multiclause_midway_failure(self):
        session_id = "test_mc_fail"
        req = ChatRequest(message="run git status and then run pytest and then git push", session_id=session_id)

        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            if "status" in clause:
                return "Clean working tree"
            elif "pytest" in clause:
                return "Failed: 1 test failed (exit code 1)"
            return "Pushed successfully"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res = await run_turn(req)
            assert res.intent == "MULTI_CLAUSE"
            assert "1 of 3 done — failed at step 2: Failed: 1 test failed (exit code 1); not run: git push" in res.response
            assert res.timings["plan_steps"][0]["status"] == "completed"
            assert res.timings["plan_steps"][1]["status"] == "failed"
            assert res.timings["plan_steps"][2]["status"] == "not_run"

    async def test_multiclause_constraint_violation_blocked(self):
        session_id = "test_mc_constraint"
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

    async def test_multiclause_approval_pause_and_resume(self):
        session_id = "test_mc_approval"
        clear_pending_multi_clause(session_id)
        req = ChatRequest(message="run git status and then run rm -rf test", session_id=session_id)

        async def fake_handler(routed, intent_res, clause, sid, memory_context=None):
            if "status" in clause:
                return "On branch main"
            # Destructive clause requires confirmation
            return "Command requires confirmation: delete files"

        with patch("app.pipeline._handle_phase3_intent", side_effect=fake_handler):
            res_pause = await run_turn(req)
            assert res_pause.intent == "MULTI_CLAUSE"
            assert "requires confirmation" in res_pause.response
            assert "Sequence paused" in res_pause.response

            pending = get_pending_multi_clause(session_id)
            assert pending is not None
            assert pending["current_index"] == 1

            # Resume by saying confirm
            confirm_req = ChatRequest(message="confirm", session_id=session_id)
            res_resume = await run_turn(confirm_req)
            assert res_resume.intent == "MULTI_CLAUSE"
            assert "All 2 steps completed successfully:" in res_resume.response
            assert get_pending_multi_clause(session_id) is None

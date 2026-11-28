"""
Tests for multi-clause command execution reliability and constraints (Sprint 1 Task 2A).
"""

import asyncio
import time
import pytest
from unittest.mock import patch, AsyncMock

from app.conversation.multi_clause import (
    split_clauses,
    extract_negative_constraints,
    violates_constraint,
    check_clause_action_verb,
    is_ambiguous_clause,
)
from app.pipeline import run_turn, ChatRequest
from app.core import session_context


class TestMultiClauseParsing:
    def test_mixed_tool_and_chat_prompt(self):
        prompt = "git status and what is the weather in Tokyo"
        cleaned, constraints = extract_negative_constraints(prompt)
        clauses = split_clauses(cleaned)
        assert clauses == ["git status", "what is the weather in Tokyo"]
        assert all(check_clause_action_verb(c) for c in clauses)

    def test_git_status_explain_diff_no_stage(self):
        prompt = "check git status, explain the diff, but do not stage anything"
        cleaned, constraints = extract_negative_constraints(prompt)
        assert any(c["key"] == "NO_STAGE" for c in constraints)
        clauses = split_clauses(cleaned)
        assert clauses == ["check git status", "explain the diff"]
        assert all(check_clause_action_verb(c) for c in clauses)

    def test_recent_commits_large_files_no_delete(self):
        prompt = "show recent commits and list large files without deleting them"
        cleaned, constraints = extract_negative_constraints(prompt)
        assert any(c["key"] == "NO_DELETE" for c in constraints)
        clauses = split_clauses(cleaned)
        assert clauses == ["show recent commits", "list large files"]
        assert all(check_clause_action_verb(c) for c in clauses)

    def test_summarize_pr_and_draft_response(self):
        prompt = "summarize the open PR and draft a response"
        cleaned, constraints = extract_negative_constraints(prompt)
        clauses = split_clauses(cleaned)
        assert clauses == ["summarize the open PR", "draft a response"]
        assert all(check_clause_action_verb(c) for c in clauses)

    def test_check_memory_and_run_tests(self):
        prompt = "check memory for user preferences and run tests"
        cleaned, constraints = extract_negative_constraints(prompt)
        clauses = split_clauses(cleaned)
        assert clauses == ["check memory for user preferences", "run tests"]
        assert all(check_clause_action_verb(c) for c in clauses)

    def test_inspect_error_propose_fix_no_apply(self):
        prompt = "inspect the latest error, propose a fix, but do not apply it"
        cleaned, constraints = extract_negative_constraints(prompt)
        assert any(c["key"] == "NO_APPLY" for c in constraints)
        clauses = split_clauses(cleaned)
        assert clauses == ["inspect the latest error", "propose a fix"]
        assert all(check_clause_action_verb(c) for c in clauses)

    def test_ambiguous_clause_detection(self):
        assert is_ambiguous_clause("do it") is True
        assert is_ambiguous_clause("just do it") is True
        assert is_ambiguous_clause("please do that") is True
        assert is_ambiguous_clause("check git status") is False
        assert is_ambiguous_clause("explain the diff") is False

    def test_negative_constraint_violations(self):
        constraints = [
            {"key": "NO_STAGE", "description": "do not stage anything"},
            {"key": "NO_DELETE", "description": "without deleting"},
            {"key": "NO_APPLY", "description": "do not apply it"},
        ]
        violated, desc = violates_constraint("git add file.py", constraints)
        assert violated is True
        assert "stage" in desc

        violated, desc = violates_constraint("delete old_logs.txt", constraints)
        assert violated is True
        assert "deleting" in desc

        violated, desc = violates_constraint("apply fix", constraints)
        assert violated is True
        assert "apply" in desc

        violated, _ = violates_constraint("check git status", constraints)
        assert violated is False


class TestMultiClausePipelineExecution:
    @pytest.mark.asyncio
    async def test_ambiguous_clause_prompts_clarification(self):
        sid = f"test_ambig_{time.time()}"
        req = ChatRequest(message="check git status and do it", session_id=sid)
        res = await run_turn(req)
        assert "ambiguous" in res.response.lower()
        assert "clarify" in res.response.lower()

    @pytest.mark.asyncio
    async def test_violates_constraint_blocks_and_halts(self):
        sid = f"test_violate_{time.time()}"
        # A sequence where a step explicitly attempts what was forbidden
        req = ChatRequest(
            message="check git status and git add ., but do not stage anything",
            session_id=sid,
        )
        res = await run_turn(req)
        assert "blocked by sequence-wide constraint" in res.response.lower() or "do not stage" in res.response.lower()

    @pytest.mark.asyncio
    async def test_continuation_timeout_expires_after_300s(self):
        sid = f"test_timeout_{time.time()}"
        # Inject an expired pending multi-clause state (> 300s old)
        session_context.set_pending_multi_clause(sid, {
            "clauses": ["step 1", "step 2"],
            "plan_steps": [{"step": 1, "status": "waiting_for_confirmation"}],
            "current_index": 0,
            "executed_results": [],
            "constraints": [],
            "confirmation_id": "conf_xyz",
            "created_at": time.time() - 301.0,  # 301 seconds ago
        })

        req = ChatRequest(message="confirm", session_id=sid)
        res = await run_turn(req)
        assert "expired" in res.response.lower()
        # Ensure pending state was cleared
        assert session_context.get_pending_multi_clause(sid) is None

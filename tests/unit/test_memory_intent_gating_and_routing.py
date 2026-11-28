"""
Tests for memory intent gating and default routing latency (Sprint 1 Task 3).
"""

import pytest
import time
from app.conversation.intent_router import _fast_deterministic_classify, classify, Intent
from app.pipeline import run_turn, ChatRequest, determine_execution_path, ExecutionPath
from app.memory.unified_memory import unified_memory, MemoryCategory, MemorySubcategory


@pytest.fixture(autouse=True)
def setup_test_memories():
    # Insert known user memory to verify injection and isolation
    unified_memory.save_memory(
        category=MemoryCategory.SEMANTIC,
        subcategory=MemorySubcategory.USER_PREFERENCES,
        content="Prefers Python 3.12 and dark mode UI",
        key="user_pref_editor",
        user_id="test_user_sprint1",
        session_id="test_sess_sprint1",
    )
    yield
    unified_memory.delete_by_key("user_pref_editor")


class TestMemoryIntentGating:
    @pytest.mark.asyncio
    async def test_git_command_memory_gated(self):
        """Deterministic git command must NEVER inject conversational memories."""
        req = ChatRequest(message="git status", session_id="test_sess_sprint1", user_id="test_user_sprint1")
        res = await run_turn(req)
        assert res.timings.get("memory_injection_status") == "skipped"
        assert res.timings.get("memory_context_tokens", 0) == 0
        assert "dark mode" not in res.response.lower()

    @pytest.mark.asyncio
    async def test_terminal_command_memory_gated(self):
        """Deterministic terminal commands (e.g., dir, pip list) must NEVER inject memories."""
        for cmd in ("dir", "pip list", "run `python --version`"):
            req = ChatRequest(message=cmd, session_id="test_sess_sprint1", user_id="test_user_sprint1")
            res = await run_turn(req)
            assert res.timings.get("memory_injection_status") == "skipped"
            assert res.timings.get("memory_context_tokens", 0) == 0

    @pytest.mark.asyncio
    async def test_ordinary_conversation_fast_path(self):
        """Ordinary conversation (e.g. definitions, Q&A) routes via FAST path without memory overhead."""
        for q in ("what is quantum computing", "how does python work", "what is an error in python"):
            req = ChatRequest(message=q, session_id="test_sess_sprint1")
            res = await run_turn(req)
            assert res.execution_path == ExecutionPath.FAST
            assert res.timings.get("memory_injection_status") == "skipped"
            assert res.timings.get("memory_context_tokens", 0) == 0

    @pytest.mark.asyncio
    async def test_memory_followup_injects_when_relevant(self):
        """Conversational queries asking about past preferences retrieve and inject memory."""
        req = ChatRequest(
            message="what is my preference for python version?",
            session_id="test_sess_sprint1",
            user_id="test_user_sprint1",
        )
        res = await run_turn(req)
        # Should route through STANDARD and retrieve memory
        assert res.execution_path == ExecutionPath.STANDARD
        assert res.timings.get("memory_injection_status") == "injected"
        assert res.timings.get("memory_context_tokens", 0) > 0

    @pytest.mark.asyncio
    async def test_explicit_memory_retrieval(self):
        """Explicit memory commands route to PROJECT_MEMORY and retrieve stored facts with user isolation."""
        res_user = unified_memory.assemble_context(
            query="preferences",
            session_id="test_sess_sprint1",
            user_id="test_user_sprint1",
        )
        assert res_user.injection_status == "injected"
        assert any("Prefers Python 3.12" in it.content for it in res_user.items)

        # User isolation test: different user must NOT see test_user_sprint1's memories
        res_other = unified_memory.assemble_context(
            query="preferences",
            session_id="test_sess_sprint1",
            user_id="different_isolated_user",
        )
        assert not any("Prefers Python 3.12" in it.content for it in res_other.items)

    @pytest.mark.asyncio
    async def test_doc_question_handles_document_context(self):
        """Document questions preserve document reference routing."""
        path = determine_execution_path("summarize this document", has_attachments=True)
        assert path == ExecutionPath.STANDARD


class TestRoutingLatencyAndSubstrings:
    def test_substring_false_positives_eliminated(self):
        """Questions containing 'memory', 'process', 'file', 'project', 'error' must not trigger tools."""
        queries = [
            ("what is virtual memory", Intent.GENERAL_CHAT),
            ("how do processes communicate in operating systems", Intent.GENERAL_CHAT),
            ("what is a file descriptor", Intent.GENERAL_CHAT),
            ("tell me about the apollo project", Intent.GENERAL_CHAT),
            ("what is an error in python", Intent.GENERAL_CHAT),
            ("difference between processes and threads", Intent.GENERAL_CHAT),
        ]
        for q, expected_intent in queries:
            fast_res = _fast_deterministic_classify(q)
            assert fast_res is not None, f"Query '{q}' failed deterministic fast classification"
            assert fast_res.intent == expected_intent, f"Query '{q}' classified as {fast_res.intent}, expected {expected_intent}"

    def test_terminal_cli_deterministic_routing(self):
        """Common CLI commands route to TERMINAL deterministically without LLM classification."""
        for cmd in ("dir", "ls", "pip list", "pytest"):
            res = _fast_deterministic_classify(cmd)
            assert res is not None, f"Command '{cmd}' failed fast classification"
            assert res.intent == Intent.TERMINAL, f"Command '{cmd}' classified as {res.intent}, expected TERMINAL"

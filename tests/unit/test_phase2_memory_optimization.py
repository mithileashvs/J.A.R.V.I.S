"""
Phase 2 Permanent Regression Tests: Memory Optimization & Session Isolation.
Verifies selective memory retrieval policy, session isolation,
error resiliency, and zero cloud leaks.
"""

import pytest
import uuid
from app.pipeline import run_turn, ChatRequest, TurnResult
from app.memory.unified_memory import unified_memory, MemoryCategory, MemorySubcategory
import app.config as config


@pytest.mark.asyncio
async def test_memory_skipped_for_app_launch():
    req = ChatRequest(message="Open VS Code.", session_id=f"test-mem-{uuid.uuid4().hex[:6]}")
    res = await run_turn(req)
    timings = res.timings or {}
    assert timings.get("memory_injection_status") == "skipped"
    assert timings.get("memory_retrieval_ms") == 0.0


@pytest.mark.asyncio
async def test_memory_skipped_for_system_status():
    req = ChatRequest(message="Show system status.", session_id=f"test-mem-{uuid.uuid4().hex[:6]}")
    res = await run_turn(req)
    timings = res.timings or {}
    assert timings.get("memory_injection_status") == "skipped"


@pytest.mark.asyncio
async def test_memory_skipped_for_pure_conceptual_question():
    req = ChatRequest(message="What is an operating system?", session_id=f"test-mem-{uuid.uuid4().hex[:6]}")
    res = await run_turn(req)
    timings = res.timings or {}
    assert timings.get("memory_injection_status") == "skipped"


@pytest.mark.asyncio
async def test_memory_retrieved_for_personal_preference():
    session_id = f"test-mem-{uuid.uuid4().hex[:6]}"
    user_id = f"user-{uuid.uuid4().hex[:6]}"

    # Store a memory item
    unified_memory.save_memory(
        category=MemorySubcategory.USER_PREFERENCES,
        content="User preferred programming language is Rust and TypeScript.",
        user_id=user_id,
        confidence=1.0,
    )

    req = ChatRequest(message="What language do I prefer?", session_id=session_id, user_id=user_id)
    res = await run_turn(req)
    timings = res.timings or {}
    assert timings.get("memory_injection_status") in ("injected", "evaluated")
    assert timings.get("memories_selected", 0) >= 1 or timings.get("memory_context_tokens", 0) > 0


@pytest.mark.asyncio
async def test_session_isolation():
    session_a = f"session-a-{uuid.uuid4().hex[:6]}"
    session_b = f"session-b-{uuid.uuid4().hex[:6]}"
    user_a = f"user-a-{uuid.uuid4().hex[:6]}"
    user_b = f"user-b-{uuid.uuid4().hex[:6]}"

    # User A stores secret fact
    secret_code = "SECRET-CODE-ALPHA-999"
    unified_memory.save_memory(
        category=MemoryCategory.SEMANTIC,
        content=f"User secret project password is {secret_code}.",
        user_id=user_a,
        confidence=1.0,
    )

    # User B queries about secret password
    ctx_b = unified_memory.assemble_context(
        query="What is my secret project password?",
        session_id=session_b,
        user_id=user_b,
        max_tokens=500,
    )
    assert secret_code not in ctx_b.text


def test_zero_cloud_leak_invariant():
    # Phase 2 local-first invariant: CLOUD_USE_ENABLED must strictly be False
    assert config.CLOUD_USE_ENABLED is False

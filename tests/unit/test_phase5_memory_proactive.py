"""
Unit tests for Phase 5: Long-Term Memory, Context & Proactive Intelligence.
"""

import time
from datetime import datetime, timezone, timedelta
import pytest

from app.memory.unified_memory import (
    MemoryCategory,
    MemoryItem,
    UnifiedMemoryEngine,
    unified_memory,
)
from app.automation.proactive_engine import (
    ProactiveActionLevel,
    PROACTIVE_ACTION_LEVELS,
    get_action_level,
    ACTION_VIEW_DETAILS,
    ACTION_ANALYZE_STORAGE,
    ACTION_RUN_SCAN,
    ACTION_CLEAN,
    ProactiveEngine,
    ProactiveConfig,
)


@pytest.fixture(autouse=True)
def clean_memory():
    """Clear memory categories before and after each test."""
    for cat in MemoryCategory:
        unified_memory.clear_category(cat)
    yield
    for cat in MemoryCategory:
        unified_memory.clear_category(cat)


# =====================================================================
# 1. 4-Category Unified Memory Partitioning
# =====================================================================

def test_memory_categories_and_persistence():
    """Verify storing items across all 4 categories."""
    w = unified_memory.save_memory(MemoryCategory.WORKING, "Active session scratchpad")
    assert w.category == "working"

    e = unified_memory.save_memory(MemoryCategory.EPISODIC, "User requested weather report at 10:00")
    assert e.category == "episodic"

    s = unified_memory.save_memory(MemoryCategory.SEMANTIC, "User prefers dark mode", key="theme_pref")
    assert s.category == "semantic"
    assert s.key == "theme_pref"

    t = unified_memory.save_memory(MemoryCategory.TASK_WORKFLOW, "Step 2 of 5 completed", key="task_101")
    assert t.category == "task_workflow"

    # Invalid category must raise ValueError
    with pytest.raises(ValueError):
        unified_memory.save_memory("invalid_random_category", "content")


# =====================================================================
# 2. Credential Redaction in Memory
# =====================================================================

def test_memory_redacts_credentials():
    """Ensure sensitive API keys, tokens, and passwords are redacted before persistence."""
    item = unified_memory.save_memory(
        MemoryCategory.SEMANTIC,
        content="Connecting using secret_token: sk-998877665544",
        key="api_config",
        metadata={"api_key": "live_secret_12345", "password": "mypassword123", "safe_val": "ok"},
    )
    assert "[REDACTED]" in item.content
    assert item.metadata["api_key"] == "[REDACTED]"
    assert item.metadata["password"] == "[REDACTED]"
    assert item.metadata["safe_val"] == "ok"


# =====================================================================
# 3. Conflict Resolution in Semantic Memory
# =====================================================================

def test_semantic_fact_conflict_resolution():
    """User facts supersede inferences; lower-confidence inferences do not overwrite user facts."""
    # 1. User asserts preference
    u_fact = unified_memory.upsert_semantic_fact(
        key="primary_editor",
        content="VS Code",
        confidence=1.0,
        source="user",
    )
    assert u_fact.content == "VS Code"
    assert u_fact.source == "user"

    # 2. System infers different editor with lower confidence -> Must be rejected / preserve user fact
    inf_fact = unified_memory.upsert_semantic_fact(
        key="primary_editor",
        content="Sublime Text",
        confidence=0.6,
        source="inference",
    )
    assert inf_fact.content == "VS Code"  # Kept original user fact

    # 3. User explicitly updates preference -> Must update successfully
    new_user_fact = unified_memory.upsert_semantic_fact(
        key="primary_editor",
        content="Cursor IDE",
        confidence=1.0,
        source="user",
    )
    assert new_user_fact.content == "Cursor IDE"
    assert new_user_fact.source == "user"


# =====================================================================
# 4. Local Lightweight Retrieval Scoring
# =====================================================================

def test_memory_scoring_and_expiration():
    """Verify relevance, recency, confidence scoring and TTL expiration filtering."""
    now_dt = datetime.now(timezone.utc).replace(tzinfo=None)

    # Item 1: High relevance match, confidence 1.0
    item1 = unified_memory.save_memory(
        MemoryCategory.SEMANTIC,
        content="Python pytest test suite optimization techniques",
        key="python_testing",
        confidence=1.0,
    )

    # Item 2: Irrelevant content
    item2 = unified_memory.save_memory(
        MemoryCategory.SEMANTIC,
        content="Baking chocolate chip cookies recipe",
        key="recipe",
        confidence=1.0,
    )

    # Item 3: Expired memory
    past_iso = (now_dt - timedelta(hours=1)).isoformat()
    item3 = unified_memory.save_memory(
        MemoryCategory.WORKING,
        content="Temporary pytest run output",
        expires_at=past_iso,
    )

    # Search for pytest
    results = unified_memory.search_memories(query="pytest python", limit=10)
    assert len(results) >= 1
    # Most relevant item should be first
    assert results[0].id == item1.id
    assert results[0].score > 0.6

    # Expired item must not appear in search results
    res_ids = [r.id for r in results]
    assert item3.id not in res_ids


# =====================================================================
# 5. Privacy, Deletion & Purge Controls
# =====================================================================

def test_memory_privacy_and_purge_controls():
    """Verify single-item deletion, key deletion, and category purge."""
    m1 = unified_memory.save_memory(MemoryCategory.WORKING, "temp item 1", key="k1")
    m2 = unified_memory.save_memory(MemoryCategory.WORKING, "temp item 2", key="k2")
    m3 = unified_memory.save_memory(MemoryCategory.EPISODIC, "turn 1", key="k3")

    # Delete single item
    assert unified_memory.delete_memory(m1.id) is True
    assert unified_memory.get_memory(m1.id) is None

    # Delete by key
    deleted_keys = unified_memory.delete_by_key("k2")
    assert deleted_keys == 1

    # Clear category
    cleared = unified_memory.clear_category(MemoryCategory.EPISODIC)
    assert cleared >= 1
    assert unified_memory.get_memory(m3.id) is None


# =====================================================================
# 6. Proactive Intelligence Action Boundaries
# =====================================================================

def test_proactive_action_level_boundaries():
    """Verify that proactive actions are strictly classified into Level 1, 2, and 3."""
    assert get_action_level(ACTION_VIEW_DETAILS) == ProactiveActionLevel.LEVEL_1_AMBIENT
    assert get_action_level(ACTION_ANALYZE_STORAGE) == ProactiveActionLevel.LEVEL_1_AMBIENT
    assert get_action_level(ACTION_RUN_SCAN) == ProactiveActionLevel.LEVEL_2_DRAFT
    assert get_action_level(ACTION_CLEAN) == ProactiveActionLevel.LEVEL_3_EXECUTION

    # Unknown actions default to Level 3 (safe default requiring confirmation)
    assert get_action_level("UNKNOWN_ACTION_XYZ") == ProactiveActionLevel.LEVEL_3_EXECUTION


def test_proactive_engine_disable_toggle():
    """Verify proactive engine respect enabled/disabled toggle."""
    cfg = ProactiveConfig(enabled=True)
    engine = ProactiveEngine(cfg)
    assert engine.enabled is True

    engine.set_enabled(False)
    assert engine.enabled is False
    assert engine.config.enabled is False


@pytest.mark.asyncio
async def test_proactive_voice_check_states():
    """Verify proactive_engine._check_voice reports correct voice states with LocalVoiceService."""
    from app.voice.local_voice_service import LocalVoiceService
    import app.voice.agent_process as ap

    engine = ProactiveEngine()
    svc = LocalVoiceService.get_instance()
    orig_ready = svc._is_ready
    orig_status = dict(ap.voice_status)

    try:
        # 1. Ready state: voice is ready -> voice_unavailable event must NOT be active
        svc._is_ready = True
        await engine._check_voice()
        assert engine._states["voice_unavailable"].is_active is False

        # 2. Warming state: stage is 'warming' (not failed) -> voice_unavailable event must NOT be active
        svc._is_ready = False
        ap.voice_status["stage"] = "warming"
        await engine._check_voice()
        assert engine._states["voice_unavailable"].is_active is False

        # 3. Unavailable state: stage is 'failed' and not ready -> voice_unavailable event MUST be active
        svc._is_ready = False
        ap.voice_status["stage"] = "failed"
        await engine._check_voice()
        assert engine._states["voice_unavailable"].is_active is True
    finally:
        svc._is_ready = orig_ready
        ap.voice_status.clear()
        ap.voice_status.update(orig_status)


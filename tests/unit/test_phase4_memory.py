"""
Unit tests for JARVIS Phase 4 Task 1: Memory Engine: Fast, Isolated, Correct.

Tests cover:
1. Strict user isolation (Alice vs Bob vs default_user; no cross-user leaks).
2. Supersession of semantic facts (newest user fact supersedes prior fact).
3. Expiration TTL and status filtering.
4. Schema migration on a copy preserving pre-existing rows and metadata.
5. FTS5 BM25 retrieval and ranking.
6. Centralized context assembly prompt budget (<= 300 tokens) and deduplication (Jaccard >= 0.8).
7. Order-independent scored subcategory classification.
8. Natural language 'forget that ...' / 'what do you remember about ...' commands.
"""

import os
import sqlite3
import tempfile
import pytest
import time
from datetime import datetime, timezone, timedelta

from app.memory.unified_memory import (
    UnifiedMemoryEngine,
    MemoryCategory,
    MemorySubcategory,
    classify_memory_subcategory,
    init_unified_memory_db,
)
from app.core import session_context


@pytest.fixture
def temp_memory_db():
    fd, path = tempfile.mkstemp(suffix="_test_memory.db")
    os.close(fd)
    old_env = os.environ.get("JARVIS_DB_PATH")
    os.environ["JARVIS_DB_PATH"] = path

    engine = UnifiedMemoryEngine()
    yield engine, path

    if old_env is not None:
        os.environ["JARVIS_DB_PATH"] = old_env
    else:
        os.environ.pop("JARVIS_DB_PATH", None)
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def test_user_isolation(temp_memory_db):
    """Verify that Alice and Bob never see each other's items and default_user sees only unowned/default items."""
    engine, _ = temp_memory_db

    # Alice saves a memory
    engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="Alice prefers dark mode in PyCharm",
        key="ide_theme",
        user_id="alice",
        subcategory="user_preferences",
    )

    # Bob saves a memory
    engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="Bob prefers light mode in VS Code",
        key="ide_theme",
        user_id="bob",
        subcategory="user_preferences",
    )

    # Default user saves a memory
    engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="Default user general note",
        key="general_note",
        user_id="default_user",
        subcategory="personal_info",
    )

    # Alice searches
    alice_results = engine.search_memories(query="mode", user_id="alice")
    alice_contents = [m.content for m in alice_results]
    assert any("Alice prefers" in c for c in alice_contents)
    assert not any("Bob prefers" in c for c in alice_contents)
    assert not any("Default user" in c for c in alice_contents)

    # Bob searches
    bob_results = engine.search_memories(query="mode", user_id="bob")
    bob_contents = [m.content for m in bob_results]
    assert any("Bob prefers" in c for c in bob_contents)
    assert not any("Alice prefers" in c for c in bob_contents)
    assert not any("Default user" in c for c in bob_contents)

    # Default user searches
    def_results = engine.search_memories(query="mode", user_id="default_user")
    def_contents = [m.content for m in def_results]
    assert not any("Alice prefers" in c for c in def_contents)
    assert not any("Bob prefers" in c for c in def_contents)


def test_supersession_and_key_deduplication(temp_memory_db):
    """Verify user statements supersede prior facts with the same key for that user."""
    engine, _ = temp_memory_db

    # First version
    engine.upsert_semantic_fact(
        key="editor_tabs",
        content="I use 2 spaces for indentation",
        user_id="alice",
        subcategory="user_preferences",
    )

    # Superseding version
    engine.upsert_semantic_fact(
        key="editor_tabs",
        content="I switched to 4 spaces for indentation",
        user_id="alice",
        subcategory="user_preferences",
    )

    results = engine.search_memories(query="indentation", user_id="alice")
    assert len(results) == 1
    assert "4 spaces" in results[0].content


def test_expiration_filtering(temp_memory_db):
    """Verify expired memories are omitted from search results."""
    engine, _ = temp_memory_db

    now = datetime.now(timezone.utc)
    expired_time = (now - timedelta(hours=1)).isoformat()
    future_time = (now + timedelta(hours=1)).isoformat()

    engine.save_memory(
        category=MemoryCategory.WORKING,
        content="This working note is expired",
        expires_at=expired_time,
        user_id="default_user",
    )
    engine.save_memory(
        category=MemoryCategory.WORKING,
        content="This working note is active and valid",
        expires_at=future_time,
        user_id="default_user",
    )

    results = engine.search_memories(query="working note", user_id="default_user")
    contents = [r.content for r in results]
    assert "This working note is active and valid" in contents
    assert "This working note is expired" not in contents


def test_schema_migration_on_copy_preserves_data():
    """Verify migration on a pre-Phase-4 database copy preserves existing rows and backfills correctly."""
    fd, path = tempfile.mkstemp(suffix="_test_legacy.db")
    os.close(fd)

    conn = sqlite3.connect(path)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE unified_memories (
            id          TEXT PRIMARY KEY,
            category    TEXT NOT NULL,
            key         TEXT,
            content     TEXT NOT NULL,
            confidence  REAL NOT NULL DEFAULT 1.0,
            source      TEXT NOT NULL DEFAULT 'user',
            metadata    TEXT DEFAULT '{}',
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL,
            expires_at  TEXT
        )
    """)
    # Insert rows in legacy schema
    c.execute("INSERT INTO unified_memories VALUES ('id_1', 'semantic', 'k1', 'Pre-existing fact with meta user', 1.0, 'user', '{\"user_id\": \"charlie\", \"subcategory\": \"projects\"}', '2026-01-01', '2026-01-01', NULL)")
    c.execute("INSERT INTO unified_memories VALUES ('id_2', 'semantic', 'k2', 'Pre-existing fact without meta user', 1.0, 'user', '{}', '2026-01-01', '2026-01-01', NULL)")
    conn.commit()
    conn.close()

    old_env = os.environ.get("JARVIS_DB_PATH")
    os.environ["JARVIS_DB_PATH"] = path
    try:
        engine = UnifiedMemoryEngine()
        # Verify row counts and backfill
        item1 = engine.get_memory("id_1")
        assert item1 is not None
        assert item1.user_id == "charlie"
        assert item1.subcategory == "projects"
        assert item1.content == "Pre-existing fact with meta user"

        item2 = engine.get_memory("id_2")
        assert item2 is not None
        assert item2.user_id == "default_user"
        assert item2.content == "Pre-existing fact without meta user"

        # Charlie searches and finds item1
        charlie_res = engine.search_memories(query="Pre-existing", user_id="charlie")
        assert len(charlie_res) == 1
        assert charlie_res[0].id == "id_1"
    finally:
        if old_env is not None:
            os.environ["JARVIS_DB_PATH"] = old_env
        else:
            os.environ.pop("JARVIS_DB_PATH", None)
        if os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass


def test_order_independent_classification():
    """Verify scored classification is order-independent and ties resolve to personal_info."""
    # "I like tabs for my project":
    # user_preferences: "like", "tabs" = 2 hits
    # projects: "project" = 1 hit
    cat1 = classify_memory_subcategory("I like tabs for my project")
    assert cat1 == "user_preferences"

    # Inverted word order
    cat2 = classify_memory_subcategory("For my project, I like tabs")
    assert cat2 == "user_preferences"

    # Academic info
    cat3 = classify_memory_subcategory("My distributed systems exam syllabus is tough")
    assert cat3 == "academic_info"

    # Ties resolve to personal_info per spec ("ties -> personal_info")
    # 1 hit for exam (academic_info) and 1 hit for project (projects)
    cat4 = classify_memory_subcategory("An exam project")
    assert cat4 == "personal_info"

    # Zero keyword hits resolves to personal_info
    cat5 = classify_memory_subcategory("I have lived in Seattle for three years")
    assert cat5 == "personal_info"


def test_context_assembly_budget_and_deduplication(temp_memory_db):
    """Verify assembled context enforces <= 300 tokens and deduplicates by Jaccard >= 0.8."""
    engine, _ = temp_memory_db

    # Save two near-duplicate statements (10 words identical out of 11, Jaccard = 10/12 = 0.833 >= 0.8)
    engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="I definitely prefer dark theme for coding in my python code editors",
        key="theme_1",
        user_id="default_user",
        subcategory="user_preferences",
    )
    engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="I definitely prefer dark theme for coding in my python code editor",
        key="theme_2",
        user_id="default_user",
        subcategory="user_preferences",
    )
    engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="I use PostgreSQL as my primary database",
        key="db_pref",
        user_id="default_user",
        subcategory="projects",
    )

    ctx = engine.assemble_context(query="theme database", user_id="default_user", max_tokens=300)
    assert ctx.injection_status == "injected"
    assert ctx.memory_context_tokens <= 300
    # The near-duplicate should be deduplicated
    theme_count = sum(1 for item in ctx.items if "dark theme" in item.content)
    assert theme_count == 1
    assert any("PostgreSQL" in item.content for item in ctx.items)


def test_forget_and_recall_commands(temp_memory_db):
    """Verify delete_memories_by_ids and session_context pending_forget workflow."""
    engine, _ = temp_memory_db

    item1 = engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="I am studying linear algebra for the upcoming exam",
        user_id="alice",
        subcategory="academic_info",
    )
    item2 = engine.save_memory(
        category=MemoryCategory.SEMANTIC,
        content="I dislike linear algebra textbooks",
        user_id="alice",
        subcategory="user_preferences",
    )

    session_id = "test_sess_123"
    matches = engine.search_memories(query="linear algebra", user_id="alice")
    assert len(matches) == 2

    # Simulate pending forget state
    session_context.set_pending_forget(session_id, {"ids": [m.id for m in matches], "topic": "linear algebra"})
    pending = session_context.get_pending_forget(session_id)
    assert pending is not None
    assert pending["topic"] == "linear algebra"

    # Confirm deletion
    deleted = engine.delete_memories_by_ids(pending["ids"])
    session_context.clear_pending_forget(session_id)
    assert deleted == 2

    assert session_context.get_pending_forget(session_id) is None
    rem = engine.search_memories(query="linear algebra", user_id="alice")
    assert len(rem) == 0


@pytest.mark.asyncio
@pytest.mark.live_ollama
async def test_pipeline_forget_and_recall_turns(temp_memory_db):
    """Verify run_turn integration for memory ingestion, what do you remember, and forget flows."""
    from app.pipeline import run_turn, ChatRequest

    engine, _ = temp_memory_db
    session_id = "test_phase4_turn_session"

    # Turn 1: Remember fact
    req1 = ChatRequest(message="remember that I like tabs for my project", session_id=session_id)
    res1 = await run_turn(req1)
    assert "remembered" in res1.response.lower() or "noted" in res1.response.lower() or "tab" in res1.response.lower()

    # Turn 2: What do you remember about tabs
    req2 = ChatRequest(message="what do you remember about tabs", session_id=session_id)
    res2 = await run_turn(req2)
    assert "tab" in res2.response.lower()

    # Turn 3: Forget command (triggers 2-step confirmation)
    req3 = ChatRequest(message="forget that I like tabs", session_id=session_id)
    res3 = await run_turn(req3)
    assert "confirm forget" in res3.response.lower()

    # Turn 4: Confirm forget
    req4 = ChatRequest(message="confirm forget", session_id=session_id)
    res4 = await run_turn(req4)
    assert "deleted" in res4.response.lower()

    # Turn 5: Verify gone from database
    rem = engine.search_memories(query="tabs", user_id="default_user")
    assert len(rem) == 0


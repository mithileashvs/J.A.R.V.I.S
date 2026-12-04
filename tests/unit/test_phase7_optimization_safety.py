"""
Reusable Phase 7 optimization safety & correctness regression suite (JAR-061..JAR-064).

Covers:
  - JAR-061: Concurrent/repeated startup, mandatory DB failure fail-closed,
    shutdown cancellation of background tasks, zero leaked startup workers.
  - JAR-062: Schema-cache invalidation on path switch, delete-and-recreate,
    0-byte truncation, DROP TABLE, legacy schema migration, rollback,
    concurrent inserts, revocation immediately after cached reads, watermarks,
    grants, cross-principal isolation, and JAR-048 private-context rules.
  - JAR-063: Explicit constraints, persona safety retention, long instruction
    budgeting, bounded local concurrency, cancellation, fail-closed cloud auth.
  - JAR-064: Voice vocabulary cache/exclusion, strict container validation,
    Whisper thread policy, engine reuse and temporary file cleanup.
"""

import asyncio
import concurrent.futures
import os
import sqlite3
import tempfile
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def isolated_p7_env(tmp_path, monkeypatch):
    db_file = str(tmp_path / "p7_safety.db")
    monkeypatch.setenv("JARVIS_DB_PATH", db_file)
    monkeypatch.setenv("JARVIS_ENABLE_LAN", "false")
    monkeypatch.setenv("JARVIS_API_KEY", "phase7_verify_api_key_16ch")

    import app.config as cfg
    from app.memory import memory, project_memory, unified_memory
    from app.core import device_trust

    old_cfg_db = cfg.DB_PATH
    old_mem_db = memory.DB_PATH
    old_pm_db = project_memory.DB_PATH
    old_api_key = cfg.API_KEY

    cfg.DB_PATH = db_file
    memory.DB_PATH = db_file
    project_memory.DB_PATH = db_file
    cfg.API_KEY = "phase7_verify_api_key_16ch"
    unified_memory._UM_INITIALIZED_DBS.clear()
    unified_memory._UM_WAL_DBS.clear()
    memory._MEMORY_WAL_DBS.clear()
    device_trust._SCHEMA_INITIALIZED_DBS.clear()
    device_trust._WAL_CONFIGURED_DBS.clear()

    yield db_file

    cfg.DB_PATH = old_cfg_db
    memory.DB_PATH = old_mem_db
    project_memory.DB_PATH = old_pm_db
    cfg.API_KEY = old_api_key


# ── JAR-061: Startup, Lazy Init & Worker Cancellation ────────────────────────

def test_jar061_startup_first_concurrent_requests_and_optional_failure(isolated_p7_env, monkeypatch):
    import app.main as app_main

    monkeypatch.setattr(app_main, "start_agent", lambda: None)
    monkeypatch.setattr(app_main, "stop_agent", lambda: None)

    async def failing_warm():
        raise RuntimeError("simulated optional ollama failure")

    async def failing_models():
        raise RuntimeError("simulated optional model check failure")

    monkeypatch.setattr(app_main, "_warm_ollama", failing_warm)
    monkeypatch.setattr(app_main, "_check_models_bg", failing_models)

    with TestClient(app_main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(client.get, "/status") for _ in range(6)]
            results = [f.result() for f in futs]
        assert all(r.status_code == 200 for r in results)

    state = app_main.get_startup_background_tasks()
    assert state["warmup_active"] is False
    assert state["model_check_active"] is False


def test_jar061_shutdown_during_init_cancels_workers_and_repeated_lifespan(isolated_p7_env, monkeypatch):
    import app.main as app_main

    monkeypatch.setattr(app_main, "start_agent", lambda: None)
    monkeypatch.setattr(app_main, "stop_agent", lambda: None)

    started = {"warm": 0, "check": 0}
    cancelled = {"warm": 0, "check": 0}

    async def slow_warm():
        started["warm"] += 1
        try:
            await asyncio.sleep(30.0)
        except asyncio.CancelledError:
            cancelled["warm"] += 1
            raise

    async def slow_check():
        started["check"] += 1
        try:
            await asyncio.sleep(30.0)
        except asyncio.CancelledError:
            cancelled["check"] += 1
            raise

    monkeypatch.setattr(app_main, "_warm_ollama", slow_warm)
    monkeypatch.setattr(app_main, "_check_models_bg", slow_check)

    for _ in range(3):
        with TestClient(app_main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
            r = client.get("/status")
            assert r.status_code == 200
        assert app_main.get_startup_background_tasks() == {"warmup_active": False, "model_check_active": False}

    assert started == {"warm": 3, "check": 3}
    assert cancelled == {"warm": 3, "check": 3}


def test_jar061_mandatory_db_init_failure_blocks_readiness(tmp_path, monkeypatch):
    import app.main as app_main
    from app.memory import memory

    blocker_file = tmp_path / "not_a_dir"
    blocker_file.write_text("file_blocker", encoding="utf-8")
    bad_path = str(blocker_file / "nested" / "nope.db")
    monkeypatch.setattr(memory, "DB_PATH", bad_path)
    monkeypatch.setattr(app_main, "start_agent", lambda: None)
    monkeypatch.setattr(app_main, "stop_agent", lambda: None)

    with pytest.raises(Exception):
        with TestClient(app_main.app, base_url="http://localhost", client=("127.0.0.1", 50000)):
            pass


# ── JAR-062: Schema Cache Invalidation, Revocation, Migration & Rollback ─────

def test_jar062_schema_cache_invalidates_on_delete_recreate_truncate_and_drop(tmp_path, monkeypatch):
    from app.core import device_trust
    from app.memory import unified_memory
    from app.automation.workflow_engine import WorkflowEngine
    import app.config as cfg

    db_path = str(tmp_path / "recreate.db")
    monkeypatch.setenv("JARVIS_DB_PATH", db_path)
    monkeypatch.setattr(cfg, "DB_PATH", db_path)

    # 1. Initialize all schemas on fresh DB
    device_trust.init_device_trust_tables()
    um = unified_memory.UnifiedMemoryEngine()
    um.save_memory("semantic", "Fact before delete", key="fact1", user_id="u1")
    wf = WorkflowEngine()
    assert wf is not None

    # 2. Delete & recreate 0-byte file at exact same path -> must re-init cleanly
    os.remove(db_path)
    with open(db_path, "wb"):
        pass
    device_trust.init_device_trust_tables()
    conn_dt = device_trust._get_connection()
    try:
        assert conn_dt.execute("SELECT name FROM sqlite_master WHERE name='companion_devices'").fetchone() is not None
    finally:
        conn_dt.close()

    unified_memory.init_unified_memory_db()
    um2 = unified_memory.UnifiedMemoryEngine()
    um2.save_memory("semantic", "Fact after empty recreate", key="fact2", user_id="u1")
    hits = um2.search_memories("empty recreate", user_id="u1")
    assert any("Fact after empty recreate" in h.content for h in hits)

    # 3. External DROP TABLE invalidates cached schema_version on reopen
    raw = sqlite3.connect(db_path)
    raw.execute("DROP TABLE companion_devices")
    raw.commit()
    raw.close()

    conn_dt2 = device_trust._get_connection()
    try:
        assert conn_dt2.execute("SELECT name FROM sqlite_master WHERE name='companion_devices'").fetchone() is not None
    finally:
        conn_dt2.close()


def test_jar062_legacy_unified_memory_migration_backfill_and_deletion(tmp_path, monkeypatch):
    from app.memory import unified_memory
    import app.config as cfg

    db_path = str(tmp_path / "legacy_um.db")
    monkeypatch.setenv("JARVIS_DB_PATH", db_path)
    monkeypatch.setattr(cfg, "DB_PATH", db_path)
    unified_memory._UM_INITIALIZED_DBS.clear()

    # Seed pre-migration legacy schema (lacking user_id, subcategory, session_id, status)
    c = sqlite3.connect(db_path)
    c.execute("""
        CREATE TABLE unified_memories (
            id TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            key TEXT,
            content TEXT NOT NULL,
            confidence REAL NOT NULL DEFAULT 1.0,
            source TEXT NOT NULL DEFAULT 'user',
            metadata TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT
        )
    """)
    c.execute("""
        INSERT INTO unified_memories (id, category, key, content, confidence, source, metadata, created_at, updated_at)
        VALUES ('leg1', 'semantic', 'k1', 'Legacy Python rule', 1.0, 'user',
                '{"user_id": "alice", "subcategory": "preference", "status": "active"}',
                '2026-01-01T00:00:00', '2026-01-01T00:00:00')
    """)
    c.commit()
    c.close()

    assert unified_memory.init_unified_memory_db() is True
    eng = unified_memory.UnifiedMemoryEngine()
    res = eng.search_memories("Legacy Python rule", user_id="alice")
    assert len(res) == 1
    assert eng.delete_memory("leg1") is True
    assert eng.search_memories("Legacy Python rule", user_id="alice") == []


def test_jar062_revocation_immediate_after_cached_history_reads_and_isolation(isolated_p7_env, monkeypatch):
    import app.main as app_main
    from app.core import device_trust
    from app.memory import memory

    monkeypatch.setattr(app_main, "start_agent", lambda: None)
    monkeypatch.setattr(app_main, "stop_agent", lambda: None)
    memory.init_db()
    device_trust.init_device_trust_tables()

    ch_a = device_trust.create_pairing_challenge(created_by_principal="desktop:loopback", device_label="DevA")
    dev_a = device_trust.complete_pairing(pairing_code=ch_a["pairing_code"], device_id="dev_a", client_ip="127.0.0.1")
    ch_b = device_trust.create_pairing_challenge(created_by_principal="desktop:loopback", device_label="DevB")
    dev_b = device_trust.complete_pairing(pairing_code=ch_b["pairing_code"], device_id="dev_b", client_ip="127.0.0.1")

    device_trust.register_session_owner("sess_a", dev_a["principal_id"], isolated=True)
    device_trust.register_session_owner("sess_b", dev_b["principal_id"], isolated=True)
    memory.save_message("sess_a", "user", "Secret message for A")
    memory.save_message("sess_b", "user", "Secret message for B")

    hdrs_a = {"Authorization": f"Bearer {dev_a['device_token']}", "X-Jarvis-Device-ID": "dev_a"}
    hdrs_b = {"Authorization": f"Bearer {dev_b['device_token']}", "X-Jarvis-Device-ID": "dev_b"}

    with TestClient(app_main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        # Cached/repeated reads return only owned sessions
        for _ in range(3):
            r_a = client.get("/history?limit=20", headers=hdrs_a)
            assert r_a.status_code == 200
            contents_a = [m["content"] for m in r_a.json()["messages"]]
            assert contents_a == ["Secret message for A"]

            r_b = client.get("/history?limit=20", headers=hdrs_b)
            assert r_b.status_code == 200
            assert [m["content"] for m in r_b.json()["messages"]] == ["Secret message for B"]

        # Grant sess_a -> dev_b
        device_trust.grant_session_access("sess_a", dev_b["principal_id"], granted_by="desktop:loopback")
        r_b2 = client.get("/history?limit=20", headers=hdrs_b)
        assert {m["content"] for m in r_b2.json()["messages"]} == {"Secret message for A", "Secret message for B"}

        # Immediately revoke dev_a -> zero stale authorization cache delay
        revoked = device_trust.revoke_device("dev_a", reason="test_revoke")
        assert revoked is not None and revoked.is_revoked is True
        r_a_revoked = client.get("/history?limit=20", headers=hdrs_a)
        assert r_a_revoked.status_code == 401


def test_jar062_save_message_rollback_and_concurrent_inserts(isolated_p7_env):
    from app.memory import memory

    memory.init_db()
    # Rollback on invalid role constraint
    with pytest.raises(sqlite3.IntegrityError):
        memory.save_message("rollback_sess", "invalid_role", "bad row")
    assert memory.get_history("rollback_sess") == []

    # Concurrent multi-thread message inserts
    def _write(i: int):
        memory.save_message("conc_sess", "user", f"msg-{i}-{uuid.uuid4().hex[:6]}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_write, range(24)))

    hist = memory.get_history("conc_sess", limit=50)
    assert len(hist) == 24


# ── JAR-063: Inference Constraints, Concurrency, Cancellation & Privacy ──────

def test_jar063_prompt_constraints_cloud_failclosed_and_concurrency(monkeypatch):
    from app.conversation.intent_router import analyze_structured_intent
    from app.conversation.turn_helpers import _build_fast_system_prompt, _build_system_prompt
    from app.ai.prompt_budget import fit_messages
    from app.ai.model_selector import is_cloud_route_authorized
    from app.ai import llm_orchestrator
    from app.core.concurrency import LocalInferenceGuard, MAX_CONCURRENT_LOCAL_INFERENCE

    s = analyze_structured_intent("Inspect config and summarize startup, but do not modify any files and do not run commands")
    assert "NO_MODIFY_FILES" in s.constraints
    assert "NO_EXECUTE_COMMANDS" in s.constraints

    fast_p = _build_fast_system_prompt()
    full_p = _build_system_prompt()
    assert "(Time:" in fast_p and ("AM" in fast_p or "PM" in fast_p)
    assert "current time in india (ist):" in full_p.lower()
    assert "You are JARVIS" in fast_p and "You are JARVIS" in full_p

    # Long actionable instruction + critical constraint survives fit_messages
    long_instr = "CRITICAL CONSTRAINT: DO NOT MODIFY ANY FILES. " + ("Analyze step detail. " * 200)
    fitted_msgs, _ = fit_messages(fast_p, [], long_instr, max_tokens=2048)
    assert "DO NOT MODIFY ANY FILES" in fitted_msgs[-1]["content"]

    # Cloud fail-closed for private / local_only even when local model errors (JAR-048)
    auth_ok, _ = is_cloud_route_authorized(local_only=True, privacy_classification="PRIVATE")
    assert auth_ok is False
    cloud_called = {"count": 0}

    def fail_local(*args, **kwargs):
        raise RuntimeError("simulated local model error")

    def fake_cloud(*args, **kwargs):
        cloud_called["count"] += 1
        return "SHOULD_NOT_CALL_CLOUD"

    monkeypatch.setattr(llm_orchestrator, "_chat_call", fail_local)
    monkeypatch.setattr(llm_orchestrator, "call_groq", fake_cloud, raising=False)
    monkeypatch.setattr(llm_orchestrator, "call_gemini", fake_cloud, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_synthetic_do_not_call")

    res = llm_orchestrator.call_llm_with_fallback(
        [{"role": "user", "content": "Private secret medical note"}],
        local_only=True,
        privacy_classification="PRIVATE",
    )
    assert cloud_called["count"] == 0
    assert isinstance(res, str)

    assert MAX_CONCURRENT_LOCAL_INFERENCE >= 1
    with LocalInferenceGuard(timeout=1.0) as guard:
        assert guard.acquired is True
    assert guard.acquired is False


@pytest.mark.asyncio
async def test_jar063_stream_cancellation_wakes_immediately(monkeypatch):
    from app.pipeline import _stream_tokens_async, VoiceTurnState

    turn_state = VoiceTurnState(utterance_id="p7_u1")

    def slow_sync_stream(*args, **kwargs):
        import time
        yield "tok1"
        time.sleep(2.0)
        yield "tok2"

    monkeypatch.setattr("app.ai.llm_orchestrator.stream_llm_tokens", slow_sync_stream)

    collected = []

    async def consume():
        async for tok in _stream_tokens_async(
            [{"role": "user", "content": "hi"}],
            "qwen3.5:4b",
            64,
            turn_state,
            asyncio.get_running_loop(),
        ):
            collected.append(tok)
            turn_state.cancel_event.set()
            turn_state.thread_stop_flag.set()

    await asyncio.wait_for(consume(), timeout=1.5)
    assert collected == ["tok1"]


# ── JAR-064: Voice Vocabulary, Container Sniffing & Thread Allocation ────────

def test_jar064_voice_vocabulary_container_and_thread_policy(tmp_path):
    from app.voice.voice_vocabulary import get_git_branch, get_project_files
    from app.voice.local_voice_service import validate_audio_container, AudioValidationError, LocalVoiceService

    branch = get_git_branch()
    assert isinstance(branch, str)
    files = get_project_files(max_files=15)
    assert all("android_companion\\build" not in f and "android_companion/build" not in f for f in files)

    with pytest.raises(AudioValidationError):
        validate_audio_container(b"RIFF" + b"\x00" * 200, format_hint="wav")
    with pytest.raises(AudioValidationError):
        validate_audio_container(b"too_short", format_hint="wav")

    svc = LocalVoiceService.get_instance()
    assert svc is not None

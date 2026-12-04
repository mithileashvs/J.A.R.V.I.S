"""
Batch 8.4 (Tasks N, O, P) Database Reliability, Online Backup/Restore, and Memory Lifecycle Tests.
"""

import sqlite3
import threading
from pathlib import Path
import pytest

from app.core.db_backup import create_backup, verify_backup, restore_backup, rollback_restore
from app.memory import memory, project_memory
from app.memory.unified_memory import UnifiedMemoryEngine, MemoryCategory


def test_task_n_dynamic_db_resolution_and_parent_dir_creation(tmp_path, monkeypatch):
    """memory & project_memory resolve nested paths, auto-create missing dirs, and honor JARVIS_DB_PATH."""
    nested = tmp_path / "deep" / "sub" / "jarvis_test.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(nested))
    monkeypatch.setattr(memory, "DB_PATH", memory._INITIAL_DB_PATH, raising=False)
    monkeypatch.setattr(project_memory, "DB_PATH", project_memory._INITIAL_DB_PATH, raising=False)

    memory.init_db()
    project_memory.init_project_memory_db()
    assert nested.exists()
    assert Path(memory.get_db_path()) == nested
    assert Path(project_memory.get_db_path()) == nested
    assert memory.checkpoint_wal("TRUNCATE") is True


def test_task_o_online_backup_during_concurrent_writes_and_restore_rollback(tmp_path, monkeypatch):
    """Hot online SQLite backup succeeds under concurrent WAL writes, detects corruption/tampering, restores, and supports rollback."""
    live_db = tmp_path / "live_jarvis.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(live_db))
    monkeypatch.setattr(memory, "DB_PATH", str(live_db), raising=False)
    memory.init_db()

    um = UnifiedMemoryEngine()
    m1 = um.save_memory(MemoryCategory.SEMANTIC, "User prefers dark mode and concise answers.", key="ui_pref", sensitivity="local_only").id
    m2 = um.save_memory(MemoryCategory.SEMANTIC, "API port is 8000 on loopback.", key="port_fact", sensitivity="public").id

    # Concurrent WAL writers while online backup runs
    errors = []
    stop_flag = threading.Event()

    def writer():
        idx = 0
        while not stop_flag.is_set() and idx < 25:
            try:
                memory.save_message("wal_sess", "user", f"Concurrent msg {idx}")
                idx += 1
            except Exception as exc:
                errors.append(exc)
                break

    t = threading.Thread(target=writer, daemon=True)
    t.start()
    bkp_dir = tmp_path / "backups"
    manifest = create_backup(str(live_db), str(bkp_dir), label="hot_wal")
    stop_flag.set()
    t.join(timeout=5.0)

    assert not errors
    bkp_file = Path(manifest["backup_file"])
    assert bkp_file.exists()
    ver = verify_backup(str(bkp_file))
    assert ver["ok"] is True
    assert ver["manifest_verified"] is True
    assert ver["fts_ok"] is True

    # Corrupt a copy -> must fail verification and refuse restore without touching live_db
    bad_bkp = tmp_path / "corrupt.db"
    bad_bkp.write_bytes(b"NOT_A_VALID_SQLITE_HEADER_1234567890")
    assert verify_backup(str(bad_bkp))["ok"] is False
    with pytest.raises(ValueError, match="fail-closed"):
        restore_backup(str(bad_bkp), str(live_db))

    # Destructive live mutation (delete m1 + add post_backup row) -> restore recovers m1
    assert um.delete_memory(m1) is True
    m_post = um.save_memory(MemoryCategory.SEMANTIC, "Transient post-backup fact", key="post_only").id
    assert um.get_memory(m1) is None

    rollback_dir = tmp_path / "rollbacks"
    res = restore_backup(str(bkp_file), str(live_db), rollback_dir=str(rollback_dir))
    assert res["ok"] is True
    assert res["post_integrity"]["ok"] is True
    assert res["rollback_snapshot"] is not None

    assert um.get_memory(m1) is not None
    assert um.get_memory(m2) is not None
    assert um.get_memory(m_post) is None

    # Rollback to pre-restore state restores m_post and forgets m1 again
    rb_res = rollback_restore(res["rollback_snapshot"], str(live_db))
    assert rb_res["ok"] is True
    assert um.get_memory(m1) is None
    assert um.get_memory(m_post) is not None


def test_task_p_memory_deletion_purges_base_and_fts_retrieval(tmp_path, monkeypatch):
    """Forgetting/clearing memory removes items from SQLite base table, FTS5 index, and live recall."""
    db_file = tmp_path / "mem_lifecycle.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(db_file))
    monkeypatch.setattr(memory, "DB_PATH", str(db_file), raising=False)
    memory.init_db()

    um = UnifiedMemoryEngine()
    secret_phrase = "zxq_private_medical_code_9941"
    mid = um.save_memory(
        MemoryCategory.SEMANTIC,
        f"Patient token {secret_phrase} must be forgettable.",
        key="secret_code",
        sensitivity="local_only",
        session_id="sess_forget_1",
    ).id
    work_id = um.save_memory(
        MemoryCategory.WORKING,
        "ephemeral scratch item zxq_working_77",
        key="scratch_work",
        session_id="sess_forget_1",
    ).id

    assert len(um.search_memories(secret_phrase)) >= 1
    assert len(um.search_memories("zxq_working_77")) >= 1

    # Delete specific fact + clear working session memory
    assert um.delete_memory(mid) is True
    assert um.clear_session_working_memory("sess_forget_1") >= 1

    assert um.get_memory(mid) is None
    assert um.get_memory(work_id) is None
    assert [m for m in um.search_memories(secret_phrase) if m.id == mid] == []
    assert [m for m in um.search_memories("zxq_working_77") if m.id == work_id] == []

    # Verify FTS5 integrity & zero stale FTS matches
    conn = sqlite3.connect(str(db_file))
    try:
        fts_hits = conn.execute(
            "SELECT count(*) FROM unified_memories_fts WHERE unified_memories_fts MATCH ?",
            (secret_phrase,),
        ).fetchone()[0]
        assert fts_hits == 0
        chk = conn.execute("PRAGMA integrity_check;").fetchone()[0]
        assert chk.lower() == "ok"
    finally:
        conn.close()


def test_jar069_restore_lock_coordination_and_cache_invalidation(tmp_path, monkeypatch):
    """JAR-069: Verify backup provenance warning, same-file refusal, active write lock refusal, and WAL cache invalidation."""
    from app.core.db_backup import invalidate_runtime_db_caches

    live_db = tmp_path / "coord_live.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(live_db))
    monkeypatch.setattr(memory, "DB_PATH", str(live_db), raising=False)
    memory.init_db()
    memory.save_message("s_coord", "user", "seed message")
    assert len(memory._MEMORY_WAL_DBS) >= 1

    man = create_backup(str(live_db), str(tmp_path / "bkps"), label="coord")
    assert "does NOT authenticate" in man["checksum_authenticity_warning"]
    ver = verify_backup(man["backup_file"])
    assert "does NOT authenticate" in ver["checksum_authenticity_warning"]

    # Refuse restoring a backup directly onto itself
    with pytest.raises(ValueError, match="cannot match"):
        restore_backup(man["backup_file"], man["backup_file"])

    # Refuse restore while an active writer holds an uncommitted BEGIN IMMEDIATE write lock
    holder = sqlite3.connect(str(live_db), timeout=5.0)
    try:
        holder.execute("BEGIN IMMEDIATE;")
        with pytest.raises(RuntimeError, match="active SQLite writers"):
            restore_backup(man["backup_file"], str(live_db))
    finally:
        holder.rollback()
        holder.close()

    # Once active connection releases lock, restore succeeds and clears runtime DB WAL caches
    memory._MEMORY_WAL_DBS.add(("stale_dummy", 1, 1))
    res = restore_backup(man["backup_file"], str(live_db), rollback_dir=str(tmp_path / "rb"))
    assert res["ok"] is True
    assert ("stale_dummy", 1, 1) not in memory._MEMORY_WAL_DBS
    invalidate_runtime_db_caches()
    assert len(memory._MEMORY_WAL_DBS) == 0

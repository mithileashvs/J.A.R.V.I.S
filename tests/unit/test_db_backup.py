"""
tests/unit/test_db_backup.py - Unit tests for SQLite online backup and restore utility.
"""

import os
import sqlite3
import pytest
from scripts.backup_db import backup_database, verify_backup, restore_database


def test_backup_and_restore_lifecycle(tmp_path):
    # 1. Create a dummy test database with realistic tables
    src_db = str(tmp_path / "test_source.db")
    backup_file = str(tmp_path / "test_backup.db")
    restore_target = str(tmp_path / "test_restored.db")

    with sqlite3.connect(src_db) as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);")
        conn.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY, content TEXT, created_at REAL);")
        conn.execute("INSERT INTO users VALUES (1, 'Alice'), (2, 'Bob');")
        conn.execute("INSERT INTO memories VALUES (10, 'Remember milk', 1000.0);")
        conn.commit()

    # 2. Perform online backup
    res_backup_path = backup_database(
        source_path=src_db,
        custom_dest=backup_file,
        verify=True
    )
    assert os.path.exists(res_backup_path)
    assert verify_backup(res_backup_path, src_db) is True

    # 3. Modify source database (simulate changes or data corruption)
    with sqlite3.connect(src_db) as conn:
        conn.execute("INSERT INTO users VALUES (3, 'Charlie');")
        conn.execute("DELETE FROM memories WHERE id = 10;")
        conn.commit()

    # 4. Restore from backup into restore_target
    restore_database(
        backup_path=res_backup_path,
        target_path=restore_target,
        create_target_backup=False
    )
    assert os.path.exists(restore_target)

    # 5. Verify restored database has original data intact
    with sqlite3.connect(restore_target) as conn:
        cur = conn.execute("PRAGMA integrity_check;")
        assert cur.fetchone()[0] == "ok"

        users = conn.execute("SELECT id, name FROM users ORDER BY id;").fetchall()
        assert users == [(1, "Alice"), (2, "Bob")]

        memories = conn.execute("SELECT id, content FROM memories;").fetchall()
        assert memories == [(10, "Remember milk")]


def test_migration_safety_backup_before_schema_change(tmp_path):
    """Test safety pattern: taking backup before migration table operations."""
    db_file = str(tmp_path / "sync_revision.db")
    migration_backup_dir = str(tmp_path / "migration_backups")

    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE sync_state (key TEXT PRIMARY KEY, version INTEGER);")
        conn.execute("INSERT INTO sync_state VALUES ('schema_ver', 1);")
        conn.commit()

    # Create safety backup before migration
    pre_migration_backup = backup_database(
        source_path=db_file,
        dest_dir=migration_backup_dir,
        verify=True
    )
    assert os.path.exists(pre_migration_backup)

    # Apply migration (e.g., adding column / upgrading)
    with sqlite3.connect(db_file) as conn:
        conn.execute("ALTER TABLE sync_state ADD COLUMN updated_at REAL;")
        conn.execute("UPDATE sync_state SET version = 2, updated_at = 12345.0;")
        conn.commit()

    # If migration needs rollback:
    rollback_file = str(tmp_path / "rollback_target.db")
    restore_database(pre_migration_backup, rollback_file, create_target_backup=False)

    with sqlite3.connect(rollback_file) as conn:
        cols = [c[1] for c in conn.execute("PRAGMA table_info(sync_state);").fetchall()]
        assert "updated_at" not in cols
        row = conn.execute("SELECT version FROM sync_state;").fetchone()
        assert row[0] == 1

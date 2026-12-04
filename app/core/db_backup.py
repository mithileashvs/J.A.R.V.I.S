"""
SQLite Online Backup, Verification, Restore & Rollback Utility (Phase 8 Batch 8.4).

Uses sqlite3.Connection.backup() so snapshots stay transactionally consistent even
while WAL-mode writers remain active, validates backups via SHA-256 + PRAGMA
integrity_check + FTS5 health checks, and performs fail-closed atomic restore
with optional pre-restore rollback preservation.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_SAFE_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CHECKSUM_PROVENANCE_WARNING = (
    "SHA-256 verifies accidental bit-rot or truncation only; it does NOT authenticate "
    "provenance if an attacker has write access to both the backup database and its .meta.json manifest."
)


def invalidate_runtime_db_caches() -> None:
    """Clear in-process SQLite WAL/schema caches after backup restore so fresh schema/data are read."""
    import sys
    for mod_name in ("app.memory.memory", "memory"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "_MEMORY_WAL_DBS"):
            mod._MEMORY_WAL_DBS.clear()
    for mod_name in ("app.memory.project_memory", "project_memory"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "_PM_WAL_DBS"):
            mod._PM_WAL_DBS.clear()
    um_mod = sys.modules.get("app.memory.unified_memory")
    if um_mod is not None and hasattr(um_mod, "_UM_WAL_DBS"):
        um_mod._UM_WAL_DBS.clear()
    dt_mod = sys.modules.get("app.core.device_trust")
    if dt_mod is not None:
        if hasattr(dt_mod, "_SCHEMA_INITIALIZED_DBS"):
            dt_mod._SCHEMA_INITIALIZED_DBS.clear()
        if hasattr(dt_mod, "_WAL_CONFIGURED_DBS"):
            dt_mod._WAL_CONFIGURED_DBS.clear()
        if hasattr(dt_mod, "_INIT_LOCK"):
            pass
    we_mod = sys.modules.get("app.automation.workflow_engine")
    if we_mod is not None and hasattr(we_mod, "workflow_engine"):
        eng = we_mod.workflow_engine
        if hasattr(eng, "_wal_db_keys"):
            eng._wal_db_keys.clear()
        if hasattr(eng, "_schema_db_keys"):
            eng._schema_db_keys.clear()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _inspect_sqlite_integrity(db_path: Path) -> dict[str, Any]:
    """Run SQLite PRAGMA integrity_check, FK check, user_version, table counts, and FTS5 check."""
    if not db_path.exists() or db_path.stat().st_size <= 0:
        return {"ok": False, "error": "Database file missing or empty."}

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        int_rows = conn.execute("PRAGMA integrity_check;").fetchall()
        integrity_msgs = [str(r[0]) for r in int_rows] if int_rows else ["no_result"]
        integrity_ok = len(integrity_msgs) == 1 and integrity_msgs[0].lower() == "ok"

        fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
        fk_ok = len(fk_rows) == 0

        user_version = int(conn.execute("PRAGMA user_version;").fetchone()[0])

        tables = [
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        table_counts: dict[str, int] = {}
        for t in tables:
            if not _SAFE_TABLE_RE.match(t) or t.endswith(("_data", "_idx", "_docsize", "_config", "_content")):
                continue
            try:
                table_counts[t] = int(conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0])
            except Exception as exc:
                return {
                    "ok": False,
                    "error": f"Failed querying table {t}: {exc}",
                    "integrity": integrity_msgs,
                }

        fts_ok = True
        if "unified_memories_fts" in tables and "unified_memories" in tables:
            try:
                # Probe FTS5 integrity via FTS5 integrity-check command & count consistency
                conn.execute("INSERT INTO unified_memories_fts(unified_memories_fts) VALUES('integrity-check');")
            except Exception as fts_exc:
                fts_ok = False
                return {
                    "ok": False,
                    "error": f"FTS5 integrity check failed: {fts_exc}",
                    "integrity": integrity_msgs,
                }

        return {
            "ok": bool(integrity_ok and fk_ok and fts_ok),
            "integrity": integrity_msgs,
            "foreign_key_violations": len(fk_rows),
            "fts_ok": fts_ok,
            "user_version": user_version,
            "table_counts": table_counts,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        if conn is not None:
            conn.close()


def create_backup(source_db_path: str, backup_dir: str, *, label: str = "manual") -> dict[str, Any]:
    """Create a verified, WAL-consistent online SQLite backup and companion SHA-256 manifest."""
    raw_src = Path(source_db_path)
    if raw_src.is_symlink():
        raise ValueError(f"Refusing backup: source DB path cannot be a symlink: {raw_src}")
    src = raw_src.resolve()
    if not src.exists() or src.stat().st_size <= 0:
        raise FileNotFoundError(f"Source SQLite database does not exist or is empty: {src}")

    src_check = _inspect_sqlite_integrity(src)
    if not src_check.get("ok"):
        raise RuntimeError(f"Refusing backup: source DB failed integrity check: {src_check}")

    out_dir_raw = Path(backup_dir)
    if out_dir_raw.exists() and not out_dir_raw.is_dir():
        raise ValueError(f"Backup destination exists and is not a directory: {out_dir_raw}")
    if out_dir_raw.is_symlink():
        raise ValueError(f"Refusing backup: destination directory cannot be a symlink: {out_dir_raw}")
    out_dir = out_dir_raw.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", label).strip("_") or "backup"
    final_db = out_dir / f"{src.stem}_{safe_label}_{ts}.db"
    suffix_idx = 1
    while final_db.exists() or final_db.resolve() == src:
        final_db = out_dir / f"{src.stem}_{safe_label}_{ts}_{suffix_idx}.db"
        suffix_idx += 1

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".jarvis_bkp_", suffix=".tmp", dir=str(out_dir))
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        src_conn = sqlite3.connect(str(src), timeout=15.0)
        dst_conn = sqlite3.connect(str(tmp_path), timeout=15.0)
        src_conn.backup(dst_conn, pages=-1)
        dst_conn.commit()
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    try:
        bkp_check = _inspect_sqlite_integrity(tmp_path)
        if not bkp_check.get("ok"):
            raise RuntimeError(f"Created backup failed post-copy verification: {bkp_check}")

        os.replace(tmp_path, final_db)
        digest = _sha256_file(final_db)
        manifest = {
            "schema": "jarvis_sqlite_backup_v1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "label": safe_label,
            "source_db": str(src),
            "backup_file": str(final_db),
            "size_bytes": final_db.stat().st_size,
            "sha256": digest,
            "integrity": bkp_check["integrity"],
            "fts_ok": bkp_check["fts_ok"],
            "user_version": bkp_check["user_version"],
            "table_counts": bkp_check["table_counts"],
            "checksum_authenticity_warning": _CHECKSUM_PROVENANCE_WARNING,
            "retention_note": "Backup snapshots retain prior data independently of subsequent live memory deletions.",
        }
        meta_path = Path(f"{final_db}.meta.json")
        meta_tmp = Path(f"{final_db}.meta.tmp")
        meta_tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.replace(meta_tmp, meta_path)
        return manifest
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def verify_backup(backup_db_path: str) -> dict[str, Any]:
    """Verify backup file SQLite integrity, FTS5 health, and optional SHA-256 manifest digest."""
    bkp = Path(backup_db_path).resolve()
    if not bkp.exists() or bkp.stat().st_size <= 0:
        return {"ok": False, "error": "Backup file missing or empty.", "backup_file": str(bkp)}

    meta_path = Path(f"{bkp}.meta.json")
    manifest_ok: Optional[bool] = None
    expected_sha: Optional[str] = None
    actual_sha = _sha256_file(bkp)
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            expected_sha = meta.get("sha256")
            if expected_sha:
                manifest_ok = (actual_sha == expected_sha)
                if not manifest_ok:
                    return {
                        "ok": False,
                        "error": "SHA-256 checksum mismatch against companion metadata manifest.",
                        "expected_sha256": expected_sha,
                        "actual_sha256": actual_sha,
                        "backup_file": str(bkp),
                    }
        except Exception as exc:
            return {"ok": False, "error": f"Corrupt metadata manifest: {exc}", "backup_file": str(bkp)}

    check = _inspect_sqlite_integrity(bkp)
    check["backup_file"] = str(bkp)
    check["sha256"] = actual_sha
    check["manifest_verified"] = manifest_ok
    check["checksum_authenticity_warning"] = _CHECKSUM_PROVENANCE_WARNING
    return check


def _cleanup_sqlite_sidecars(db_path: Path) -> None:
    for ext in ("-wal", "-shm"):
        side = Path(f"{db_path}{ext}")
        if side.exists():
            side.unlink()


def restore_backup(
    backup_db_path: str,
    target_db_path: str,
    *,
    rollback_dir: Optional[str] = None,
) -> dict[str, Any]:
    """
    Fail-closed restore from verified backup onto target_db_path.
    Verifies backup integrity before touching the live database, rejects symlinks and
    identical source/target paths, checks exclusive lock coordination, creates a pre-restore
    rollback snapshot when rollback_dir is supplied and target exists, cleans stale WAL/SHM
    sidecars atomically, invalidates in-process DB caches, and re-verifies the restored database.
    """
    raw_bkp = Path(backup_db_path)
    raw_target = Path(target_db_path)
    if raw_bkp.is_symlink() or raw_target.is_symlink():
        raise ValueError("Restore aborted (fail-closed): symlink source/target paths are forbidden.")

    verification = verify_backup(backup_db_path)
    if not verification.get("ok"):
        raise ValueError(f"Restore aborted (fail-closed): backup verification failed: {verification}")

    bkp_resolved = raw_bkp.resolve()
    target = raw_target.resolve()
    if bkp_resolved == target:
        raise ValueError("Restore aborted (fail-closed): backup path cannot match live target database path.")
    target.parent.mkdir(parents=True, exist_ok=True)

    # Coordinate with active DB writers before mutating target_db_path:
    # if an active WAL writer holds an incompatible lock or refuses exclusive checkpoint, abort cleanly.
    if target.exists() and target.stat().st_size > 0:
        coord_conn: Optional[sqlite3.Connection] = None
        try:
            coord_conn = sqlite3.connect(str(target), timeout=2.0)
            coord_conn.execute("PRAGMA busy_timeout = 1000;")
            coord_conn.execute("BEGIN IMMEDIATE;")
            coord_conn.rollback()
            coord_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except sqlite3.OperationalError as lock_exc:
            raise RuntimeError(
                f"Restore aborted: active SQLite writers/connections hold target database '{target}': {lock_exc}"
            ) from lock_exc
        finally:
            if coord_conn is not None:
                coord_conn.close()

    rollback_manifest: Optional[dict[str, Any]] = None
    if target.exists() and target.stat().st_size > 0 and rollback_dir:
        rollback_manifest = create_backup(str(target), rollback_dir, label="pre_restore_rollback")

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".jarvis_restore_", suffix=".tmp", dir=str(target.parent))
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        src_conn = sqlite3.connect(str(Path(backup_db_path).resolve()), timeout=15.0)
        dst_conn = sqlite3.connect(str(tmp_path), timeout=15.0)
        src_conn.backup(dst_conn, pages=-1)
        dst_conn.commit()
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    try:
        pre_swap_check = _inspect_sqlite_integrity(tmp_path)
        if not pre_swap_check.get("ok"):
            raise RuntimeError(f"Staged restore failed integrity verification: {pre_swap_check}")

        _cleanup_sqlite_sidecars(target)
        os.replace(tmp_path, target)
        _cleanup_sqlite_sidecars(target)
        invalidate_runtime_db_caches()

        post_check = _inspect_sqlite_integrity(target)
        if not post_check.get("ok"):
            raise RuntimeError(f"Post-restore integrity verification failed: {post_check}")

        return {
            "ok": True,
            "restored_from": str(Path(backup_db_path).resolve()),
            "target_db": str(target),
            "rollback_snapshot": rollback_manifest,
            "post_integrity": post_check,
        }
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def rollback_restore(rollback_snapshot: dict[str, Any], target_db_path: str) -> dict[str, Any]:
    """Revert target_db_path to the pre-restore rollback snapshot produced by restore_backup."""
    bkp_file = rollback_snapshot.get("backup_file")
    if not bkp_file:
        raise ValueError("Missing backup_file in rollback_snapshot.")
    return restore_backup(str(bkp_file), target_db_path, rollback_dir=None)

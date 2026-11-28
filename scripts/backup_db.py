#!/usr/bin/env python3
"""
scripts/backup_db.py - Safe online SQLite backup utility for J.A.R.V.I.S.

Uses sqlite3.Connection.backup() to produce a point-in-time consistent backup
even if the backend or concurrent threads are writing to the database.

Usage:
  python scripts/backup_db.py
  python scripts/backup_db.py --output-dir data/backups/
  python scripts/backup_db.py --verify
  python scripts/backup_db.py --restore data/backups/jarvis_memory_backup_20261118_120000.db --target jarvis_memory.db
"""

import os
import sys
import argparse
import sqlite3
import datetime
import shutil

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def backup_database(
    source_path: str = "jarvis_memory.db",
    dest_dir: str = "data/backups",
    custom_dest: str = None,
    verify: bool = True
) -> str:
    """
    Perform a safe online backup using SQLite's backup API.
    Returns the absolute path to the backup file.
    """
    abs_source = os.path.abspath(source_path)
    if not os.path.exists(abs_source):
        raise FileNotFoundError(f"Source database not found: {abs_source}")

    if custom_dest:
        dest_path = os.path.abspath(custom_dest)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    else:
        abs_dest_dir = os.path.abspath(dest_dir)
        os.makedirs(abs_dest_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = os.path.splitext(os.path.basename(abs_source))[0]
        dest_path = os.path.join(abs_dest_dir, f"{base_name}_backup_{timestamp}.db")

    # Connect to source and destination
    source_conn = sqlite3.connect(abs_source, timeout=10.0)
    dest_conn = sqlite3.connect(dest_path)

    try:
        # SQLite online backup API handles locks and concurrency cleanly
        source_conn.backup(dest_conn, pages=100, progress=None)
    finally:
        dest_conn.close()
        source_conn.close()

    if verify:
        verify_backup(dest_path, abs_source)

    return dest_path


def verify_backup(backup_path: str, original_path: str = None) -> bool:
    """
    Verify backup integrity using PRAGMA integrity_check and table count sanity.
    """
    if not os.path.exists(backup_path):
        raise FileNotFoundError(f"Backup file not found: {backup_path}")

    with sqlite3.connect(backup_path, timeout=5.0) as conn:
        cur = conn.execute("PRAGMA integrity_check;")
        res = cur.fetchall()
        if not res or res[0][0] != "ok":
            raise RuntimeError(f"Backup integrity check failed: {res}")

        # Check table counts
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        table_names = [t[0] for t in tables]

    if original_path and os.path.exists(original_path):
        with sqlite3.connect(original_path, timeout=5.0) as orig_conn:
            orig_tables = orig_conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
            orig_names = [t[0] for t in orig_tables]
            # Ensure all tables are present
            missing = set(orig_names) - set(table_names)
            if missing:
                raise RuntimeError(f"Backup is missing tables: {missing}")

    return True


def restore_database(backup_path: str, target_path: str, create_target_backup: bool = True) -> None:
    """
    Restore database from backup file, optionally backing up the target first.
    """
    abs_backup = os.path.abspath(backup_path)
    abs_target = os.path.abspath(target_path)

    if not os.path.exists(abs_backup):
        raise FileNotFoundError(f"Backup file not found: {abs_backup}")

    verify_backup(abs_backup)

    if os.path.exists(abs_target) and create_target_backup:
        pre_restore_backup = f"{abs_target}.pre_restore_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        shutil.copy2(abs_target, pre_restore_backup)
        print(f"Safety snapshot created at {pre_restore_backup}")

    backup_conn = sqlite3.connect(abs_backup)
    target_conn = sqlite3.connect(abs_target)
    try:
        backup_conn.backup(target_conn)
    finally:
        target_conn.close()
        backup_conn.close()

    verify_backup(abs_target)
    print(f"Database successfully restored to {abs_target}")


def main():
    parser = argparse.ArgumentParser(description="J.A.R.V.I.S. SQLite Safe Backup Utility")
    parser.add_argument("--db", default="jarvis_memory.db", help="Source SQLite database path")
    parser.add_argument("--output-dir", default="data/backups", help="Directory for backup files")
    parser.add_argument("--output-file", default=None, help="Explicit destination file path")
    parser.add_argument("--verify", action="store_true", default=True, help="Verify integrity after backup")
    parser.add_argument("--restore", default=None, help="Backup file to restore from")
    parser.add_argument("--target", default="jarvis_memory.db", help="Target path for restore")
    args = parser.parse_args()

    if args.restore:
        print(f"Restoring from {args.restore} to {args.target}...")
        restore_database(args.restore, args.target)
        sys.exit(0)

    print(f"Backing up database: {args.db} -> {args.output_file or args.output_dir}...")
    try:
        backup_file = backup_database(
            source_path=args.db,
            dest_dir=args.output_dir,
            custom_dest=args.output_file,
            verify=args.verify
        )
        print(f"Backup created and verified successfully: {backup_file}")
        sys.exit(0)
    except Exception as e:
        print(f"Backup error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

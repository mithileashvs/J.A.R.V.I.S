"""
app/api/sync.py - Monotonic Revision-Based Reliable Sync & Conflict Resolution (Phase 4 Task Y1).

Features:
- sync_meta table with a monotonically increasing integer revision counter.
- Pull by since_rev: returns rows where rev > since_rev, ordered by rev, paged, plus high_water_rev.
- Push with base_rev and op_id:
  * base_rev == server rev -> accept, assign new rev.
  * base_rev < server rev -> conflict resolved by type-specific rules:
    - tasks: completed status wins over edit.
    - notes: keep both, create conflict copy for losing client version.
    - reminders: server wins unless client edited due time.
    - delete vs edit: tombstone wins.
  * Losing versions always written to sync_conflicts and returned to client.
- op_id idempotency: replaying push with identical op_id produces no duplicate changes.
- Backward compatibility: accepts ?since=<iso> and old push formats for legacy clients.
- All times stored as timezone-aware UTC ISO strings.
"""

import json
import time
import sqlite3
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Request, Query
from pydantic import BaseModel, Field

import memory
from app.core import device_tracker
from app.automation import reminders

router = APIRouter(tags=["sync"])


def init_sync_db(conn: Optional[sqlite3.Connection] = None) -> None:
    """Initialize synchronization metadata, operations, and conflicts tables."""
    close_after = False
    if conn is None:
        conn = memory.get_connection()
        close_after = True

    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sync_meta (
            key TEXT PRIMARY KEY,
            val INTEGER NOT NULL DEFAULT 0
        );
    """)
    cursor.execute("INSERT OR IGNORE INTO sync_meta (key, val) VALUES ('current_rev', 0);")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sync_ops (
            op_id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            result_rev INTEGER NOT NULL,
            applied_at TEXT NOT NULL
        );
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sync_conflicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            client_base_rev INTEGER NOT NULL,
            server_rev INTEGER NOT NULL,
            resolution TEXT NOT NULL,
            losing_data_json TEXT NOT NULL,
            winning_data_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
    """)

    # Ensure rev column and triggers exist on notes, tasks, and reminders
    for table in ("notes", "tasks", "reminders"):
        try:
            cursor.execute(f"PRAGMA table_info({table})")
            cols = [r[1] for r in cursor.fetchall()]
            if cols:
                if "rev" not in cols:
                    cursor.execute(f"ALTER TABLE {table} ADD COLUMN rev INTEGER NOT NULL DEFAULT 0;")
                    cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_rev ON {table}(rev);")

                cursor.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS trg_{table}_rev_ins AFTER INSERT ON {table} WHEN (NEW.rev IS NULL OR NEW.rev = 0)
                    BEGIN
                        UPDATE sync_meta SET val = val + 1 WHERE key = 'current_rev';
                        UPDATE {table} SET rev = (SELECT val FROM sync_meta WHERE key = 'current_rev') WHERE id = NEW.id;
                    END;
                """)
                cursor.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS trg_{table}_rev_upd AFTER UPDATE ON {table} WHEN (NEW.rev = OLD.rev)
                    BEGIN
                        UPDATE sync_meta SET val = val + 1 WHERE key = 'current_rev';
                        UPDATE {table} SET rev = (SELECT val FROM sync_meta WHERE key = 'current_rev') WHERE id = NEW.id;
                    END;
                """)
        except Exception:
            pass

    conn.commit()
    if close_after:
        conn.close()


def _get_next_rev(cursor: sqlite3.Cursor) -> int:
    cursor.execute("UPDATE sync_meta SET val = val + 1 WHERE key = 'current_rev'")
    row = cursor.execute("SELECT val FROM sync_meta WHERE key = 'current_rev'").fetchone()
    return int(row[0] if row else 1)


def get_current_rev() -> int:
    conn = memory.get_connection()
    c = conn.cursor()
    init_sync_db(conn)
    row = c.execute("SELECT val FROM sync_meta WHERE key = 'current_rev'").fetchone()
    conn.close()
    return int(row[0] if row else 0)


def set_current_rev(rev: int) -> None:
    conn = memory.get_connection()
    c = conn.cursor()
    init_sync_db(conn)
    c.execute("UPDATE sync_meta SET val = ? WHERE key = 'current_rev'", (rev,))
    conn.commit()
    conn.close()


def sync_backfill_revisions() -> int:
    """Backfill revision numbers for existing records lacking rev, ordered by updated_at."""
    conn = memory.get_connection()
    c = conn.cursor()
    init_sync_db(conn)

    row = c.execute("SELECT val FROM sync_meta WHERE key = 'current_rev'").fetchone()
    current_rev = int(row[0] if row else 0)

    unassigned = []
    for tbl in ("notes", "reminders", "tasks"):
        for r in c.execute(f"SELECT id, updated_at FROM {tbl} WHERE rev = 0 ORDER BY updated_at ASC").fetchall():
            unassigned.append((tbl, r["id"], r["updated_at"] or ""))

    unassigned.sort(key=lambda x: x[2])
    for tbl, e_id, _ in unassigned:
        current_rev += 1
        c.execute(f"UPDATE {tbl} SET rev = ? WHERE id = ?", (current_rev, e_id))

    c.execute("UPDATE sync_meta SET val = ? WHERE key = 'current_rev'", (current_rev,))
    conn.commit()
    conn.close()
    return current_rev


def get_entity_rev(entity_type: str, entity_id: str | int) -> int:
    """Fetch the current revision number for a specific entity."""
    conn = memory.get_connection()
    c = conn.cursor()
    init_sync_db(conn)
    row = c.execute(f"SELECT rev FROM {entity_type} WHERE id = ?", (str(entity_id),)).fetchone()
    conn.close()
    return int(row["rev"]) if row and row["rev"] is not None else 0


def get_sync_conflicts(entity_type: Optional[str] = None, entity_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve recorded conflicts from sync_conflicts table."""
    conn = memory.get_connection()
    c = conn.cursor()
    init_sync_db(conn)
    if entity_type and entity_id:
        rows = c.execute(
            "SELECT * FROM sync_conflicts WHERE entity_type = ? AND entity_id = ? ORDER BY id ASC",
            (entity_type, str(entity_id)),
        ).fetchall()
    elif entity_type:
        rows = c.execute(
            "SELECT * FROM sync_conflicts WHERE entity_type = ? ORDER BY id ASC", (entity_type,),
        ).fetchall()
    else:
        rows = c.execute("SELECT * FROM sync_conflicts ORDER BY id ASC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


class PushSyncPayload(BaseModel):
    device: Optional[str] = "phone"
    notes: Optional[List[Dict[str, Any]]] = Field(default_factory=list)
    reminders: Optional[List[Dict[str, Any]]] = Field(default_factory=list)
    tasks: Optional[List[Dict[str, Any]]] = Field(default_factory=list)


@router.get("/api/sync/changes")
@router.get("/sync/changes")
async def api_sync_changes(
    request: Request,
    since_rev: Optional[int] = Query(None, description="Monotonic integer revision cursor"),
    since: Optional[str] = Query(None, description="Legacy ISO timestamp cursor for backward compatibility"),
    limit: int = Query(100, description="Page limit"),
    types: Optional[str] = Query("notes,reminders,tasks", description="Comma-separated entity types"),
):
    """
    Returns changes since the given revision (or legacy ISO timestamp cursor).
    Deleted records are returned as tombstones: {"id": <id>, "deleted_at": <iso>, "rev": <rev>}.
    """
    device_header = request.headers.get("X-Device", "laptop")
    device_tracker.record_device_activity(device_header)

    req_types = {t.strip().lower() for t in (types or "notes,reminders,tasks").split(",")}
    server_time = datetime.now(timezone.utc).isoformat()
    changes: Dict[str, List[Dict[str, Any]]] = {}

    conn = memory.get_connection()
    init_sync_db(conn)
    cursor = conn.cursor()

    high_water_rev = get_current_rev()

    # 1. Notes
    if "notes" in req_types:
        notes_list = []
        if since_rev is not None:
            cursor.execute("SELECT * FROM notes WHERE rev > ? ORDER BY rev ASC LIMIT ?", (since_rev, limit))
        elif since:
            cursor.execute("SELECT * FROM notes WHERE updated_at > ? ORDER BY updated_at ASC LIMIT ?", (since, limit))
        else:
            cursor.execute("SELECT * FROM notes WHERE deleted_at IS NULL ORDER BY rev ASC LIMIT ?", (limit,))
        for r in cursor.fetchall():
            row = dict(r)
            if row.get("deleted_at"):
                notes_list.append({"id": row["id"], "deleted_at": row["deleted_at"], "rev": row.get("rev", 0)})
            else:
                notes_list.append({
                    "id": row["id"],
                    "title": row["title"],
                    "content": row["content"],
                    "is_pinned": bool(row["is_pinned"]),
                    "is_archived": bool(row["is_archived"]),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "version": row.get("version", 1),
                    "rev": row.get("rev", 0),
                    "origin_device": row.get("origin_device", "laptop"),
                })
        changes["notes"] = notes_list

    # 2. Reminders & Timers
    if "reminders" in req_types:
        reminders_list = []
        if since_rev is not None:
            cursor.execute("SELECT * FROM reminders WHERE rev > ? ORDER BY rev ASC LIMIT ?", (since_rev, limit))
        elif since:
            cursor.execute("SELECT * FROM reminders WHERE updated_at > ? ORDER BY updated_at ASC LIMIT ?", (since, limit))
        else:
            cursor.execute("SELECT * FROM reminders WHERE deleted_at IS NULL ORDER BY rev ASC LIMIT ?", (limit,))
        for r in cursor.fetchall():
            row = dict(r)
            if row.get("deleted_at"):
                reminders_list.append({
                    "id": row["id"],
                    "client_id": row.get("client_id") or str(row["id"]),
                    "deleted_at": row["deleted_at"],
                    "rev": row.get("rev", 0),
                })
            else:
                formatted = reminders._format_reminder_dict(row)
                formatted["rev"] = row.get("rev", 0)
                reminders_list.append(formatted)
        changes["reminders"] = reminders_list

    # 3. Tasks
    if "tasks" in req_types:
        tasks_list = []
        if since_rev is not None:
            cursor.execute("SELECT * FROM tasks WHERE rev > ? ORDER BY rev ASC LIMIT ?", (since_rev, limit))
        elif since:
            cursor.execute("SELECT * FROM tasks WHERE updated_at > ? ORDER BY updated_at ASC LIMIT ?", (since, limit))
        else:
            cursor.execute("SELECT * FROM tasks WHERE deleted_at IS NULL ORDER BY rev ASC LIMIT ?", (limit,))
        for r in cursor.fetchall():
            row = dict(r)
            if row.get("deleted_at"):
                tasks_list.append({"id": row["id"], "deleted_at": row["deleted_at"], "rev": row.get("rev", 0)})
            else:
                tasks_list.append({
                    "id": row["id"],
                    "title": row["title"],
                    "description": row.get("description", ""),
                    "priority": row.get("priority", "medium"),
                    "status": row.get("status", "pending"),
                    "progress": row.get("progress", 0),
                    "due_date": row.get("due_date"),
                    "category": row.get("category", "general"),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "version": row.get("version", 1),
                    "rev": row.get("rev", 0),
                    "origin_device": row.get("origin_device", "laptop"),
                })
        changes["tasks"] = tasks_list

    # Fetch any conflicts since since_rev
    conflicts = []
    if since_rev is not None:
        cursor.execute("SELECT * FROM sync_conflicts WHERE server_rev > ? ORDER BY id ASC", (since_rev,))
        conflicts = [dict(r) for r in cursor.fetchall()]

    conn.close()

    return {
        "status": "ok",
        "server_time": server_time,
        "since_rev": since_rev,
        "high_water_rev": high_water_rev,
        "since": since,
        "changes": changes,
        "conflicts": conflicts,
    }


@router.post("/api/sync/push")
@router.post("/sync/push")
async def api_sync_push(payload: PushSyncPayload, request: Request):
    """
    Batch push endpoint with monotonic revision tracking, op_id idempotency,
    and type-specific conflict resolution rules.
    """
    dev = payload.device or request.headers.get("X-Device", "phone")
    device_tracker.record_device_activity(dev)
    now_iso = datetime.now(timezone.utc).isoformat()

    conn = memory.get_connection()
    init_sync_db(conn)
    cursor = conn.cursor()

    applied_counts = {"notes": 0, "reminders": 0, "tasks": 0}
    conflicts_list = []
    conflicts_ignored = 0

    # 1. Process Notes
    for n in (payload.notes or []):
        nid = str(n.get("id"))
        if not nid:
            continue
        op_id = n.get("op_id")
        base_rev = n.get("base_rev")
        upd = now_iso
        del_at = n.get("deleted_at")
        ver = int(n.get("version") or 1)

        # Idempotency check
        if op_id:
            existing_op = cursor.execute("SELECT * FROM sync_ops WHERE op_id = ?", (op_id,)).fetchone()
            if existing_op:
                continue

        existing_row = cursor.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
        existing = dict(existing_row) if existing_row else None

        if existing:
            # Backward compatibility for legacy push without base_rev: LWW by updated_at
            if base_rev is None and n.get("updated_at") and existing.get("updated_at") and n.get("updated_at") < existing.get("updated_at"):
                conflicts_ignored += 1
                continue

            server_rev = int(existing.get("rev") or 0)
            is_conflict = (base_rev is not None and base_rev < server_rev)

            # Check tombstone vs edit
            if existing.get("deleted_at") and not del_at:
                # Tombstone wins over edit
                conf = {
                    "entity_type": "notes",
                    "entity_id": nid,
                    "client_base_rev": base_rev or 0,
                    "server_rev": server_rev,
                    "resolution": "tombstone_won",
                    "losing_data_json": json.dumps(n),
                    "winning_data_json": json.dumps(existing),
                    "created_at": now_iso,
                }
                cursor.execute("""
                    INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                    VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                """, conf)
                conflicts_list.append(conf)
                if op_id:
                    cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'notes', ?, ?, ?)", (op_id, nid, server_rev, now_iso))
                continue

            if is_conflict:
                # Notes rule: keep both and mark one as a conflict copy
                conf_id = f"{nid}_conflict_{int(time.time() * 1000)}"
                conf_title = f"{n.get('title', 'Note')} (Conflict Copy)"
                conf_rev = _get_next_rev(cursor)
                cursor.execute("""
                    INSERT INTO notes (id, title, content, is_pinned, is_archived, created_at, updated_at, version, origin_device, rev)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    conf_id,
                    conf_title,
                    n.get("content", ""),
                    1 if n.get("is_pinned") else 0,
                    1 if n.get("is_archived") else 0,
                    now_iso,
                    now_iso,
                    ver,
                    dev,
                    conf_rev,
                ))
                conf = {
                    "entity_type": "notes",
                    "entity_id": nid,
                    "client_base_rev": base_rev or 0,
                    "server_rev": server_rev,
                    "resolution": f"note_conflict_copy_created:{conf_id}",
                    "losing_data_json": json.dumps(n),
                    "winning_data_json": json.dumps(existing),
                    "created_at": now_iso,
                }
                cursor.execute("""
                    INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                    VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                """, conf)
                conflicts_list.append(conf)
                applied_counts["notes"] += 1
                if op_id:
                    cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'notes', ?, ?, ?)", (op_id, conf_id, conf_rev, now_iso))
                continue

            # No conflict -> apply update
            new_rev = _get_next_rev(cursor)
            if del_at:
                cursor.execute("""
                    UPDATE notes SET deleted_at = ?, updated_at = ?, version = ?, rev = ? WHERE id = ?
                """, (del_at, upd, ver, new_rev, nid))
            else:
                cursor.execute("""
                    UPDATE notes
                    SET title = ?, content = ?, is_pinned = ?, is_archived = ?, updated_at = ?, version = ?, origin_device = ?, rev = ?
                    WHERE id = ?
                """, (
                    n.get("title", ""),
                    n.get("content", ""),
                    1 if n.get("is_pinned") else 0,
                    1 if n.get("is_archived") else 0,
                    upd,
                    ver,
                    dev,
                    new_rev,
                    nid,
                ))
            applied_counts["notes"] += 1
            if op_id:
                cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'notes', ?, ?, ?)", (op_id, nid, new_rev, now_iso))
        else:
            if not del_at:
                new_rev = _get_next_rev(cursor)
                cursor.execute("""
                    INSERT INTO notes (id, title, content, is_pinned, is_archived, created_at, updated_at, version, origin_device, rev)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    nid,
                    n.get("title", "Untitled Note"),
                    n.get("content", ""),
                    1 if n.get("is_pinned") else 0,
                    1 if n.get("is_archived") else 0,
                    n.get("created_at") or now_iso,
                    upd,
                    ver,
                    dev,
                    new_rev,
                ))
                applied_counts["notes"] += 1
                if op_id:
                    cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'notes', ?, ?, ?)", (op_id, nid, new_rev, now_iso))

    # 2. Process Tasks
    for t in (payload.tasks or []):
        tid = str(t.get("id"))
        if not tid:
            continue
        op_id = t.get("op_id")
        base_rev = t.get("base_rev")
        upd = now_iso
        del_at = t.get("deleted_at")
        ver = int(t.get("version") or 1)

        if op_id:
            existing_op = cursor.execute("SELECT * FROM sync_ops WHERE op_id = ?", (op_id,)).fetchone()
            if existing_op:
                continue

        existing_row = cursor.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        existing = dict(existing_row) if existing_row else None

        if existing:
            # Backward compatibility for legacy push without base_rev: LWW by updated_at
            if base_rev is None and t.get("updated_at") and existing.get("updated_at") and t.get("updated_at") < existing.get("updated_at"):
                conflicts_ignored += 1
                continue

            server_rev = int(existing["rev"] or 0)
            is_conflict = (base_rev is not None and base_rev < server_rev)

            if existing.get("deleted_at") and not del_at:
                conf = {
                    "entity_type": "tasks",
                    "entity_id": tid,
                    "client_base_rev": base_rev or 0,
                    "server_rev": server_rev,
                    "resolution": "tombstone_won",
                    "losing_data_json": json.dumps(t),
                    "winning_data_json": json.dumps(existing),
                    "created_at": now_iso,
                }
                cursor.execute("""
                    INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                    VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                """, conf)
                conflicts_list.append(conf)
                if op_id:
                    cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'tasks', ?, ?, ?)", (op_id, tid, server_rev, now_iso))
                continue

            if is_conflict:
                # Tasks rule: completed status wins over edit
                c_status = (t.get("status") or "").lower()
                s_status = (existing["status"] or "").lower()
                if c_status in ("completed", "done") and s_status not in ("completed", "done"):
                    # Client completed wins!
                    new_rev = _get_next_rev(cursor)
                    cursor.execute("""
                        UPDATE tasks SET status = 'completed', updated_at = ?, rev = ? WHERE id = ?
                    """, (upd, new_rev, tid))
                    conf = {
                        "entity_type": "tasks",
                        "entity_id": tid,
                        "client_base_rev": base_rev or 0,
                        "server_rev": server_rev,
                        "resolution": "task_completed_won",
                        "losing_data_json": json.dumps(dict(existing)),
                        "winning_data_json": json.dumps(t),
                        "created_at": now_iso,
                    }
                    cursor.execute("""
                        INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                        VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                    """, conf)
                    conflicts_list.append(conf)
                    applied_counts["tasks"] += 1
                    if op_id:
                        cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'tasks', ?, ?, ?)", (op_id, tid, new_rev, now_iso))
                    continue
                else:
                    # Server state wins
                    conf = {
                        "entity_type": "tasks",
                        "entity_id": tid,
                        "client_base_rev": base_rev or 0,
                        "server_rev": server_rev,
                        "resolution": "task_server_won",
                        "losing_data_json": json.dumps(t),
                        "winning_data_json": json.dumps(existing),
                        "created_at": now_iso,
                    }
                    cursor.execute("""
                        INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                        VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                    """, conf)
                    conflicts_list.append(conf)
                    if op_id:
                        cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'tasks', ?, ?, ?)", (op_id, tid, server_rev, now_iso))
                    continue

            # No conflict
            new_rev = _get_next_rev(cursor)
            if del_at:
                cursor.execute("""
                    UPDATE tasks SET deleted_at = ?, updated_at = ?, version = ?, rev = ? WHERE id = ?
                """, (del_at, upd, ver, new_rev, tid))
            else:
                cursor.execute("""
                    UPDATE tasks
                    SET title = ?, description = ?, priority = ?, status = ?, progress = ?,
                        due_date = ?, category = ?, updated_at = ?, version = ?, origin_device = ?, rev = ?
                    WHERE id = ?
                """, (
                    t.get("title", ""),
                    t.get("description", ""),
                    t.get("priority", "medium"),
                    t.get("status", "pending"),
                    t.get("progress", 0),
                    t.get("due_date"),
                    t.get("category", "general"),
                    upd,
                    ver,
                    dev,
                    new_rev,
                    tid,
                ))
            applied_counts["tasks"] += 1
            if op_id:
                cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'tasks', ?, ?, ?)", (op_id, tid, new_rev, now_iso))
        else:
            if not del_at:
                new_rev = _get_next_rev(cursor)
                cursor.execute("""
                    INSERT INTO tasks (
                        id, title, description, priority, status, progress, due_date, category, created_at, updated_at, version, origin_device, rev
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    tid,
                    t.get("title", "Task"),
                    t.get("description", ""),
                    t.get("priority", "medium"),
                    t.get("status", "pending"),
                    t.get("progress", 0),
                    t.get("due_date"),
                    t.get("category", "general"),
                    t.get("created_at") or now_iso,
                    upd,
                    ver,
                    dev,
                    new_rev,
                ))
                applied_counts["tasks"] += 1
                if op_id:
                    cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'tasks', ?, ?, ?)", (op_id, tid, new_rev, now_iso))

    # 3. Process Reminders
    for r in (payload.reminders or []):
        rid = r.get("id")
        cid = r.get("client_id") or (str(rid) if rid else None)
        op_id = r.get("op_id")
        base_rev = r.get("base_rev")
        upd = now_iso
        del_at = r.get("deleted_at")
        ver = int(r.get("version") or 1)

        if op_id:
            existing_op = cursor.execute("SELECT * FROM sync_ops WHERE op_id = ?", (op_id,)).fetchone()
            if existing_op:
                continue

        existing_row = None
        if rid and (isinstance(rid, int) or (isinstance(rid, str) and rid.isdigit())):
            existing_row = cursor.execute("SELECT * FROM reminders WHERE id = ?", (int(rid),)).fetchone()
        if not existing_row and cid:
            existing_row = cursor.execute("SELECT * FROM reminders WHERE client_id = ?", (str(cid),)).fetchone()
        existing = dict(existing_row) if existing_row else None

        if existing:
            # Backward compatibility for legacy push without base_rev: LWW by updated_at
            if base_rev is None and r.get("updated_at") and existing.get("updated_at") and r.get("updated_at") < existing.get("updated_at"):
                conflicts_ignored += 1
                continue

            server_rev = int(existing["rev"] or 0)
            is_conflict = (base_rev is not None and base_rev < server_rev)

            if existing.get("deleted_at") and not del_at:
                conf = {
                    "entity_type": "reminders",
                    "entity_id": str(existing["id"]),
                    "client_base_rev": base_rev or 0,
                    "server_rev": server_rev,
                    "resolution": "tombstone_won",
                    "losing_data_json": json.dumps(r),
                    "winning_data_json": json.dumps(existing),
                    "created_at": now_iso,
                }
                cursor.execute("""
                    INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                    VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                """, conf)
                conflicts_list.append(conf)
                if op_id:
                    cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'reminders', ?, ?, ?)", (op_id, str(existing["id"]), server_rev, now_iso))
                continue

            if is_conflict:
                # Reminders rule: server wins unless user edited the due time
                c_due = r.get("dueTime") or r.get("due_at")
                s_due = existing["due_at"]
                if c_due and s_due and str(c_due) != str(s_due):
                    # Client edited due time -> client wins
                    new_rev = _get_next_rev(cursor)
                    cursor.execute("""
                        UPDATE reminders SET due_at = ?, updated_at = ?, rev = ? WHERE id = ?
                    """, (c_due, upd, new_rev, existing["id"]))
                    conf = {
                        "entity_type": "reminders",
                        "entity_id": str(existing["id"]),
                        "client_base_rev": base_rev or 0,
                        "server_rev": server_rev,
                        "resolution": "reminder_client_due_time_won",
                        "losing_data_json": json.dumps(dict(existing)),
                        "winning_data_json": json.dumps(r),
                        "created_at": now_iso,
                    }
                    cursor.execute("""
                        INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                        VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                    """, conf)
                    conflicts_list.append(conf)
                    applied_counts["reminders"] += 1
                    if op_id:
                        cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'reminders', ?, ?, ?)", (op_id, str(existing["id"]), new_rev, now_iso))
                    continue
                else:
                    # Server wins
                    conf = {
                        "entity_type": "reminders",
                        "entity_id": str(existing["id"]),
                        "client_base_rev": base_rev or 0,
                        "server_rev": server_rev,
                        "resolution": "reminder_server_won",
                        "losing_data_json": json.dumps(r),
                        "winning_data_json": json.dumps(existing),
                        "created_at": now_iso,
                    }
                    cursor.execute("""
                        INSERT INTO sync_conflicts (entity_type, entity_id, client_base_rev, server_rev, resolution, losing_data_json, winning_data_json, created_at)
                        VALUES (:entity_type, :entity_id, :client_base_rev, :server_rev, :resolution, :losing_data_json, :winning_data_json, :created_at)
                    """, conf)
                    conflicts_list.append(conf)
                    if op_id:
                        cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'reminders', ?, ?, ?)", (op_id, str(existing["id"]), server_rev, now_iso))
                    continue

            # No conflict
            new_rev = _get_next_rev(cursor)
            if del_at:
                cursor.execute("""
                    UPDATE reminders SET deleted_at = ?, status = 'CANCELLED', updated_at = ?, version = ?, rev = ?
                    WHERE id = ?
                """, (del_at, upd, ver, new_rev, existing["id"]))
            else:
                cursor.execute("""
                    UPDATE reminders
                    SET text = ?, due_at = ?, status = ?, kind = ?, snoozed_until = ?, dismissed_at = ?,
                        completed_at = ?, details = ?, recurrence = ?, updated_at = ?, version = ?, origin_device = ?, rev = ?
                    WHERE id = ?
                """, (
                    r.get("title") or r.get("text") or existing["text"],
                    r.get("dueTime") or r.get("due_at") or existing["due_at"],
                    r.get("status") or existing["status"],
                    r.get("kind") or existing.get("kind") or "reminder",
                    r.get("snoozed_until"),
                    r.get("dismissed_at"),
                    r.get("completed_at"),
                    r.get("details", ""),
                    r.get("recurrence", "none"),
                    upd,
                    ver,
                    dev,
                    new_rev,
                    existing["id"],
                ))
            applied_counts["reminders"] += 1
            if op_id:
                cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'reminders', ?, ?, ?)", (op_id, str(existing["id"]), new_rev, now_iso))
        else:
            if not del_at:
                new_rev = _get_next_rev(cursor)
                text = r.get("title") or r.get("text") or "Reminder"
                due = r.get("dueTime") or r.get("due_at") or now_iso
                cursor.execute("""
                    INSERT INTO reminders (
                        session_id, text, due_at, created_at, status, client_id, updated_at, details, recurrence, kind, origin_device, version, rev
                    ) VALUES ('sync', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    text,
                    due,
                    r.get("created_at") or now_iso,
                    r.get("status") or "PENDING",
                    str(cid) if cid else None,
                    upd,
                    r.get("details", ""),
                    r.get("recurrence", "none"),
                    r.get("kind", "reminder"),
                    dev,
                    ver,
                    new_rev,
                ))
                applied_counts["reminders"] += 1
                if op_id:
                    cursor.execute("INSERT OR REPLACE INTO sync_ops VALUES (?, 'reminders', ?, ?, ?)", (op_id, str(cursor.lastrowid), new_rev, now_iso))

    conn.commit()
    conn.close()

    return {
        "status": "ok",
        "server_time": now_iso,
        "high_water_rev": get_current_rev(),
        "applied": applied_counts,
        "conflicts": conflicts_list,
        "conflicts_ignored": conflicts_ignored,
    }

import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Optional
from app.config import DB_PATH

logger = logging.getLogger("jarvis-memory")
_INITIAL_DB_PATH = DB_PATH
_MEMORY_WAL_DBS: set[tuple[str, int, int]] = set()


def get_db_path() -> str:
    """Resolve effective database path honoring explicit monkeypatches, env overrides, and app.config."""
    if DB_PATH != _INITIAL_DB_PATH:
        return DB_PATH
    env_p = os.getenv("JARVIS_DB_PATH", "").strip()
    if env_p:
        return env_p
    import app.config as _cfg
    return getattr(_cfg, "DB_PATH", DB_PATH)


def _mem_file_identity(path: str) -> Optional[tuple[str, int, int]]:
    abs_p = os.path.abspath(path)
    try:
        st = os.stat(abs_p)
        if st.st_size <= 0:
            return None
        return (abs_p, int(st.st_dev), int(st.st_ino))
    except OSError:
        return None


# ── Database Setup ─────────────────────────────────────────
def get_connection() -> sqlite3.Connection:
    target_path = get_db_path()
    if target_path != ":memory:" and not target_path.startswith("file:"):
        parent = os.path.dirname(os.path.abspath(target_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
    last_err: Optional[sqlite3.OperationalError] = None
    conn: Optional[sqlite3.Connection] = None
    for attempt in range(3):
        try:
            conn = sqlite3.connect(target_path, check_same_thread=False, timeout=10.0)
            break
        except sqlite3.OperationalError as exc:
            last_err = exc
            if attempt < 2 and "unable to open" in str(exc).lower():
                time.sleep(0.025 * (attempt + 1))
                continue
            raise
    if conn is None:
        raise last_err or sqlite3.OperationalError("unable to open database file")
    ident = _mem_file_identity(target_path)
    try:
        if ident is None or ident not in _MEMORY_WAL_DBS:
            conn.execute("PRAGMA journal_mode = WAL;")
            if ident is not None:
                _MEMORY_WAL_DBS.add(ident)
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
    except Exception:
        pass
    conn.row_factory = sqlite3.Row
    return conn


def checkpoint_wal(mode: str = "TRUNCATE") -> bool:
    """Flush WAL frames safely back to the main SQLite database file."""
    allowed = {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}
    safe_mode = mode.upper() if mode and mode.upper() in allowed else "TRUNCATE"
    conn = get_connection()
    try:
        conn.execute(f"PRAGMA wal_checkpoint({safe_mode});")
        return True
    except Exception:
        return False
    finally:
        conn.close()


def init_db():
    """Create all tables if they don't exist."""
    conn = get_connection()
    cursor = conn.cursor()

    # Conversations table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id  TEXT    NOT NULL,
            role        TEXT    NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
            content     TEXT    NOT NULL,
            timestamp   TEXT    NOT NULL,
            metadata    TEXT    DEFAULT '{}'
        )
    """)

    # Sessions table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id          TEXT    PRIMARY KEY,
            created_at  TEXT    NOT NULL,
            updated_at  TEXT    NOT NULL,
            title       TEXT    DEFAULT 'JARVIS Session',
            message_count INTEGER DEFAULT 0
        )
    """)

    # System events table (tracks agent starts, errors, status changes)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS system_events (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type  TEXT    NOT NULL,
            message     TEXT    NOT NULL,
            timestamp   TEXT    NOT NULL
        )
    """)

    # Small key/value table for state that belongs to the store itself
    # rather than to any one session. Currently holds exactly one key,
    # history_watermark — see set_history_watermark() below.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS meta (
            key         TEXT PRIMARY KEY,
            value       TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        )
    """)

    # Notes table for cross-device synchronization and persistent memory
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notes (
            id          TEXT PRIMARY KEY,
            title       TEXT NOT NULL,
            content     TEXT NOT NULL DEFAULT '',
            is_pinned   INTEGER NOT NULL DEFAULT 0,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL
        )
    """)

    # Performance Optimization (Audit Phase 3 & 7):
    # Index conversations by session_id + timestamp/id, and system_events by timestamp.
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversations_timestamp ON conversations(timestamp)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversations_session_ts ON conversations(session_id, timestamp)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversations_session_id ON conversations(session_id, id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_system_events_timestamp ON system_events(timestamp)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notes_updated ON notes(updated_at)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notes_pinned ON notes(is_pinned)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notes_archived ON notes(is_archived)")

    # Safely migrate schema for cross-device sync (Phase 4 Task 3)
    cursor.execute("PRAGMA table_info(notes)")
    note_cols = [r[1] for r in cursor.fetchall()]
    if "deleted_at" not in note_cols:
        cursor.execute("ALTER TABLE notes ADD COLUMN deleted_at TEXT")
    if "version" not in note_cols:
        cursor.execute("ALTER TABLE notes ADD COLUMN version INTEGER DEFAULT 1")
    if "origin_device" not in note_cols:
        cursor.execute("ALTER TABLE notes ADD COLUMN origin_device TEXT DEFAULT 'laptop'")

    conn.commit()
    conn.close()
    print("[JARVIS] Database initialised.")


# ── History watermark ('clear the chat' that survives a refresh) ──
# ROOT CAUSE of "clear the chat doesn't clear after refresh": the
# frontend mints a brand-new random sessionId on every page load and
# never persists it, so POST /sessions/clear could only ever delete the
# rows of the session that was current at that moment. But the UI
# renders GET /history with NO session_id, which is get_all_history() —
# every session's messages, including all the older ones clear never
# touched. So the list emptied on screen and came straight back on
# reload.
#
# The watermark is the boundary the UI's own view respects: after a
# clear, nothing recorded at or before that instant is returned by the
# history readers, whichever session it belonged to. Deleting every
# session outright would be the destructive alternative; this keeps the
# stored record intact (export still works) while making "cleared"
# actually mean cleared everywhere the user can see it — including the
# voice greeting, which reads get_all_history().
def _get_meta_on_cursor(cursor: sqlite3.Cursor, key: str) -> Optional[str]:
    try:
        cursor.execute("SELECT value FROM meta WHERE key = ?", (key,))
        row = cursor.fetchone()
    except sqlite3.OperationalError:
        return None
    return row["value"] if row else None


def _get_meta(key: str) -> Optional[str]:
    conn = get_connection()
    cursor = conn.cursor()
    try:
        return _get_meta_on_cursor(cursor, key)
    finally:
        conn.close()


def _set_meta(key: str, value: str) -> None:
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    cursor.execute("""
        INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
    """, (key, value, now))
    conn.commit()
    conn.close()


def get_history_watermark() -> Optional[str]:
    """ISO timestamp; messages at or before it are hidden from history
    reads. None when the chat has never been cleared."""
    return _get_meta("history_watermark")


_orig_get_history_watermark = get_history_watermark


def _read_history_watermark(cursor: sqlite3.Cursor) -> Optional[str]:
    if get_history_watermark is _orig_get_history_watermark:
        return _get_meta_on_cursor(cursor, "history_watermark")
    return get_history_watermark()


def set_history_watermark(timestamp: Optional[str] = None) -> str:
    ts = timestamp or datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    _set_meta("history_watermark", ts)
    return ts


# ── Session Management ─────────────────────────────────────
def create_session(session_id: str) -> dict:
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()

    cursor.execute("""
        INSERT OR IGNORE INTO sessions (id, created_at, updated_at, title)
        VALUES (?, ?, ?, ?)
    """, (session_id, now, now, "JARVIS Session"))

    conn.commit()
    conn.close()
    return {"session_id": session_id, "created_at": now}


def get_session(session_id: str) -> Optional[dict]:
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM sessions WHERE id = ?", (session_id,))
    row = cursor.fetchone()
    conn.close()

    if row:
        return dict(row)
    return None


def list_sessions() -> list:
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT * FROM sessions
        ORDER BY updated_at DESC
        LIMIT 50
    """)
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Chat History popup support ──────────────────────────────
# Additive only — no new storage. Every session already exists in the
# `sessions` table (created automatically by save_message); this only
# derives a human-readable label for it, since `title` has always been
# the fixed placeholder "JARVIS Session" and was never intended to be
# shown as a list of distinguishable conversations before now.
_TITLE_MAX_LEN = 42


def _derive_session_title(session_id: str, cursor: Optional[sqlite3.Cursor] = None) -> str:
    """First real user message in the session, trimmed to a short label."""
    own_conn = None
    if cursor is None:
        own_conn = get_connection()
        cursor = own_conn.cursor()
    try:
        cursor.execute("""
            SELECT content FROM conversations
            WHERE session_id = ? AND role = 'user'
            ORDER BY timestamp ASC
            LIMIT 1
        """, (session_id,))
        row = cursor.fetchone()
    finally:
        if own_conn is not None:
            own_conn.close()
    if not row or not (row["content"] or "").strip():
        return "JARVIS Session"
    text = " ".join(row["content"].split())
    if len(text) <= _TITLE_MAX_LEN:
        return text
    return text[:_TITLE_MAX_LEN].rstrip() + "…"


def validate_history_limit(limit: Any, default: int = 50, min_limit: int = 1, max_limit: int = 100) -> int:
    """
    Validate and clamp pagination limit parameters across history and sessions (JAR-019).
    Rejects non-positive limits with ValueError; handles malformed types safely; bounds excessive limits.
    """
    if limit is None:
        return default
    try:
        val = int(limit)
    except (TypeError, ValueError):
        raise ValueError(f"Limit must be an integer, got: {limit!r}")
    if val < min_limit:
        raise ValueError(f"Limit must be at least {min_limit}, got: {val}")
    if val > max_limit:
        return max_limit
    return val


def list_previous_sessions(exclude_session_id: Optional[str] = None, limit: int = 50) -> list:
    """Sessions for the Chat History popup: every session that has at
    least one message, excluding the caller's own current session (the
    right-side Chats panel already shows that one — this must never
    duplicate it), newest first, with a derived display title.

    Sessions cleared via the history watermark (memory.set_history_
    watermark) are naturally excluded too: watermark filtering already
    happens in get_history/get_all_history, and a session with zero
    remaining messages after the watermark is treated as empty here as
    well, via message_count.
    """
    safe_limit = validate_history_limit(limit, default=50, min_limit=1, max_limit=100)
    conn = get_connection()
    try:
        cursor = conn.cursor()
        watermark = _read_history_watermark(cursor)

        if watermark:
            cursor.execute("""
                SELECT s.id, s.created_at, s.updated_at,
                       COUNT(c.id) AS visible_count
                FROM sessions s
                LEFT JOIN conversations c
                    ON c.session_id = s.id AND c.timestamp > ?
                GROUP BY s.id
                HAVING visible_count > 0
                ORDER BY s.updated_at DESC
                LIMIT ?
            """, (watermark, safe_limit + 1))
        else:
            cursor.execute("""
                SELECT s.id, s.created_at, s.updated_at,
                       s.message_count AS visible_count
                FROM sessions s
                WHERE s.message_count > 0
                ORDER BY s.updated_at DESC
                LIMIT ?
            """, (safe_limit + 1,))
        rows = [dict(r) for r in cursor.fetchall()]

        result = []
        for row in rows:
            if exclude_session_id and row["id"] == exclude_session_id:
                continue
            result.append({
                "session_id": row["id"],
                "title": _derive_session_title(row["id"], cursor=cursor),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "message_count": row["visible_count"],
            })
            if len(result) >= limit:
                break
        return result
    finally:
        conn.close()


# ── Message Management ─────────────────────────────────────
def save_message(
    session_id: str,
    role: str,
    content: str,
    metadata: Optional[dict] = None
) -> dict:
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    meta = json.dumps(metadata or {})

    try:
        # Ensure session exists inside the same connection & transaction (1 conn instead of 2)
        cursor.execute("""
            INSERT OR IGNORE INTO sessions (id, created_at, updated_at, title)
            VALUES (?, ?, ?, ?)
        """, (session_id, now, now, "JARVIS Session"))
        # Check for immediate duplicate persistence (retry within 1.5s with identical session_id, role, content)
        cursor.execute("""
            SELECT id, timestamp, metadata FROM conversations
            WHERE session_id = ? AND role = ? AND content = ?
            ORDER BY id DESC LIMIT 1
        """, (session_id, role, content))
        existing = cursor.fetchone()
        if existing:
            try:
                prev_time = datetime.fromisoformat(existing["timestamp"])
                curr_time = datetime.fromisoformat(now)
                if abs((curr_time - prev_time).total_seconds()) <= 1.5:
                    return {
                        "id":         existing["id"],
                        "session_id": session_id,
                        "role":       role,
                        "content":    content,
                        "timestamp":  existing["timestamp"],
                        "metadata":   json.loads(existing["metadata"] or "{}"),
                    }
            except Exception:
                pass

        cursor.execute("""
            INSERT INTO conversations (session_id, role, content, timestamp, metadata)
            VALUES (?, ?, ?, ?, ?)
        """, (session_id, role, content, now, meta))

        # Update session message count and timestamp
        cursor.execute("""
            UPDATE sessions
            SET updated_at = ?, message_count = message_count + 1
            WHERE id = ?
        """, (now, session_id))

        msg_id = cursor.lastrowid
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

    return {
        "id":         msg_id,
        "session_id": session_id,
        "role":       role,
        "content":    content,
        "timestamp":  now,
        "metadata":   metadata or {}
    }


def get_history(session_id: str, limit: int = 50) -> list:
    safe_limit = validate_history_limit(limit, default=50, min_limit=1, max_limit=100)
    conn = get_connection()
    cursor = conn.cursor()

    watermark = _read_history_watermark(cursor)
    if watermark:
        cursor.execute("""
            SELECT * FROM (
                SELECT * FROM conversations
                WHERE session_id = ? AND timestamp > ?
                ORDER BY timestamp DESC
                LIMIT ?
            ) sub
            ORDER BY timestamp ASC
        """, (session_id, watermark, safe_limit))
    else:
        cursor.execute("""
            SELECT * FROM (
                SELECT * FROM conversations
                WHERE session_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
            ) sub
            ORDER BY timestamp ASC
        """, (session_id, safe_limit))

    rows = cursor.fetchall()
    conn.close()

    result = []
    for r in rows:
        row_dict = dict(r)
        row_dict["metadata"] = json.loads(row_dict.get("metadata", "{}"))
        result.append(row_dict)
    return result


def get_all_history(limit: int = 100) -> list:
    safe_limit = validate_history_limit(limit, default=100, min_limit=1, max_limit=200)
    conn = get_connection()
    cursor = conn.cursor()

    watermark = _read_history_watermark(cursor)
    if watermark:
        cursor.execute("""
            SELECT c.*, s.title as session_title
            FROM conversations c
            JOIN sessions s ON c.session_id = s.id
            WHERE c.timestamp > ?
            ORDER BY c.timestamp DESC
            LIMIT ?
        """, (watermark, safe_limit))
    else:
        cursor.execute("""
            SELECT c.*, s.title as session_title
            FROM conversations c
            JOIN sessions s ON c.session_id = s.id
            ORDER BY c.timestamp DESC
            LIMIT ?
        """, (safe_limit,))

    rows = cursor.fetchall()
    conn.close()

    result = []
    for r in rows:
        row_dict = dict(r)
        row_dict["metadata"] = json.loads(row_dict.get("metadata", "{}"))
        result.append(row_dict)
    return result


def clear_session_history(session_id: str, clear_attachments: bool = True) -> bool:
    """
    Clear stored messages for a session (JAR-016).
    Also purges working session memory and session attachments when clear_attachments=True,
    while strictly preserving long-term semantic facts, user preferences, notes, and project facts.
    """
    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "DELETE FROM conversations WHERE session_id = ?",
            (session_id,)
        )
        cursor.execute(
            "UPDATE sessions SET message_count = 0 WHERE id = ?",
            (session_id,)
        )
        conn.commit()
    finally:
        conn.close()

    if clear_attachments:
        try:
            from app.conversation.turn_helpers import clear_session_attachment_cache
            clear_session_attachment_cache(session_id)
        except Exception:
            pass

        try:
            from app.memory.unified_memory import unified_memory
            unified_memory.clear_session_working_memory(session_id)
        except Exception:
            pass

    return True


def request_purge_confirmation(
    user_id: str,
    principal_id: str,
    max_age_seconds: float = 60.0,
) -> str:
    """
    Request a cryptographically random, short-lived confirmation token
    bound to the specific principal and destructive purge operation (JAR-046).
    """
    if not user_id or not user_id.strip():
        raise ValueError("user_id is required to request purge confirmation.")
    if not principal_id or not principal_id.strip():
        raise ValueError("principal_id is required to request purge confirmation.")

    from app.tools.permissions import permission_manager
    confirmation = permission_manager.request_confirmation_sync(
        tool_name="purge_all_user_data",
        args={"user_id": user_id, "operation": "purge_all_user_data"},
        reason=f"Authorize complete destructive deletion of user data for '{user_id}' owned by '{principal_id}'",
        principal_id=principal_id,
        max_age_seconds=max_age_seconds,
    )
    return confirmation.id


def approve_purge_confirmation(confirmation_id: str, principal_id: str) -> bool:
    """Explicitly approve a pending purge confirmation as the authenticated principal (JAR-046)."""
    if not confirmation_id or not principal_id:
        return False
    from app.tools.permissions import permission_manager
    res = permission_manager.resolve_confirmation(
        confirmation_id=confirmation_id,
        approved=True,
        expected_tool="purge_all_user_data",
        principal_id=principal_id,
        max_age_seconds=60.0,
    )
    return bool(res and res.approved)


def purge_all_user_data(
    user_id: str = "default_user",
    confirmation_id: Optional[str] = None,
    principal_id: Optional[str] = None,
    confirm_token: Optional[str] = None,
) -> dict:
    """
    Comprehensive user data purge for account deletion, GDPR/privacy requests, or isolated test teardowns (JAR-016, JAR-041, JAR-046).
    Atomically removes conversations, notes, unified memories, and attachments.

    SECURITY INVARIANT (JAR-046):
    Requires explicit cryptographic confirmation issued through request_purge_confirmation()
    AND explicitly approved through approve_purge_confirmation() by the authenticated principal.
    Merely generating a token does NOT authorize deletion; unapproved tokens are strictly rejected.
    Consumed tokens are invalidated to prevent concurrent or replay attacks.
    Predictable confirmation tokens (such as 'CONFIRM_PURGE_<user_id>') are strictly rejected.

    PHYSICAL ERASURE NOTICE:
    SQLite transactional rollback applies to database rows only; physically deleted files on disk
    cannot be restored via SQLite rollback. Multi-table SQL records commit first under BEGIN IMMEDIATE;
    subsequent filesystem unlinks are tracked and any filesystem errors are reported in 'filesystem_errors'.
    """
    # Reject legacy predictable confirmation token format
    token = confirmation_id or confirm_token
    if not token or not isinstance(token, str) or token.startswith("CONFIRM_PURGE_") or len(token) < 16:
        raise PermissionError(
            "Destructive purge authorization rejected: token is predictable, missing, or invalid. "
            "A cryptographically secure confirmation token from request_purge_confirmation() is required."
        )

    if not principal_id or not principal_id.strip():
        raise PermissionError(
            "Destructive purge authorization rejected: authenticated principal_id is required."
        )

    # Verify and consume explicitly approved confirmation (guarantees unapproved tokens are rejected, single-use, non-replay, TTL, identity)
    from app.tools.permissions import permission_manager
    permission_manager.consume_approved_confirmation(
        confirmation_id=token,
        expected_tool="purge_all_user_data",
        expected_args={"user_id": user_id, "operation": "purge_all_user_data"},
        principal_id=principal_id,
    )

    conn = get_connection()
    cursor = conn.cursor()
    counts = {"filesystem_errors": []}
    try:
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute("DELETE FROM conversations")
        counts["conversations"] = cursor.rowcount
        cursor.execute("DELETE FROM sessions")
        counts["sessions"] = cursor.rowcount
        cursor.execute("DELETE FROM notes")
        counts["notes"] = cursor.rowcount
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

    try:
        from app.memory.unified_memory import unified_memory
        u_res = unified_memory.purge_user_data(user_id)
        counts.update(u_res)
    except Exception as e:
        logger.warning(f"[memory] Error purging unified memories for {user_id}: {e}")

    try:
        from app.conversation.turn_helpers import clear_all_attachment_caches
        clear_all_attachment_caches()
    except Exception as e:
        counts["filesystem_errors"].append(str(e))
        logger.warning(f"[memory] Error clearing attachment caches during purge: {e}")

    return counts


# ── System Events ──────────────────────────────────────────
def log_event(event_type: str, message: str):
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()

    cursor.execute("""
        INSERT INTO system_events (event_type, message, timestamp)
        VALUES (?, ?, ?)
    """, (event_type, message, now))

    conn.commit()
    conn.close()


def get_recent_events(limit: int = 20, event_type_prefix: Optional[str] = None) -> list:
    """
    Feature 16 — the read side of the audit log. `event_type_prefix` is
    optional and backward compatible (existing callers passing just
    `limit` are unaffected); it lets a caller like main.py's "recent
    activity" command ask specifically for `workflow:`-prefixed events
    without introducing a second logging system or table.
    """
    conn = get_connection()
    cursor = conn.cursor()

    if event_type_prefix:
        cursor.execute("""
            SELECT * FROM system_events
            WHERE event_type LIKE ?
            ORDER BY timestamp DESC
            LIMIT ?
        """, (f"{event_type_prefix}%", limit))
    else:
        cursor.execute("""
            SELECT * FROM system_events
            ORDER BY timestamp DESC
            LIMIT ?
        """, (limit,))

    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


class AuditLogError(Exception):
    """Feature 16 — raised when the audit log can't be read/cleared due
    to a genuine storage problem, so callers (main.py) can tell that
    apart from "the log is just empty" and report it honestly instead
    of pretending the clear succeeded."""


def clear_events() -> int:
    """
    Feature 16 — explicitly, safely clear the workflow audit log.
    Never called implicitly: main.py only reaches this after the user
    has explicitly confirmed the action in a separate turn. Returns the
    number of rows removed (0 for an already-empty log — that's a
    normal, non-error outcome, not treated as a failure).
    """
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS c FROM system_events")
        count = cursor.fetchone()["c"]
        if count:
            cursor.execute("DELETE FROM system_events")
            conn.commit()
        conn.close()
        return count
    except sqlite3.Error as e:
        raise AuditLogError(f"Could not clear the audit log: {e}") from e


# ── Stats ──────────────────────────────────────────────────
def get_stats() -> dict:
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) as total FROM conversations")
    total_messages = cursor.fetchone()["total"]

    cursor.execute("SELECT COUNT(*) as total FROM sessions")
    total_sessions = cursor.fetchone()["total"]

    cursor.execute("""
        SELECT COUNT(*) as total FROM conversations
        WHERE timestamp >= datetime('now', '-1 day')
    """)
    messages_today = cursor.fetchone()["total"]

    cursor.execute("""
        SELECT content, timestamp FROM conversations
        WHERE role = 'user'
        ORDER BY timestamp DESC
        LIMIT 1
    """)
    last_row = cursor.fetchone()
    last_message = dict(last_row) if last_row else None

    conn.close()

    return {
        "total_messages":  total_messages,
        "total_sessions":  total_sessions,
        "messages_today":  messages_today,
        "last_message":    last_message,
    }

def export_session_markdown(session_id: str) -> Optional[str]:
    """Export a session's conversation history as Markdown."""
    session = get_session(session_id)

    if not session:
        return None

    messages = get_history(session_id, limit=1000)

    lines = [
        f"# {session.get('title', 'JARVIS Session')}",
        "",
        f"**Session ID:** `{session_id}`",
        "",
        "---",
        "",
    ]

    for message in messages:
        role = message.get("role", "unknown").upper()
        content = message.get("content", "").strip()
        timestamp = message.get("timestamp", "")

        lines.append(f"## {role}")
        if timestamp:
            lines.append(f"*{timestamp}*")
        lines.append("")
        lines.append(content)
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


# ── Note Management (Feature 18 & Android Companion Sync) ────────────
def create_or_update_note(
    note_id: str,
    title: str,
    content: str = "",
    is_pinned: bool = False,
    is_archived: bool = False,
    created_at: Optional[str] = None,
    updated_at: Optional[str] = None
) -> dict:
    """Create or update a note with idempotent last-write-wins conflict resolution."""
    conn = get_connection()
    cursor = conn.cursor()
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    c_at = created_at or now
    u_at = updated_at or now

    cursor.execute("""
        INSERT INTO notes (id, title, content, is_pinned, is_archived, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            content = excluded.content,
            is_pinned = excluded.is_pinned,
            is_archived = excluded.is_archived,
            updated_at = excluded.updated_at
        WHERE excluded.updated_at >= notes.updated_at
    """, (note_id, title, content, 1 if is_pinned else 0, 1 if is_archived else 0, c_at, u_at))
    conn.commit()

    cursor.execute("SELECT * FROM notes WHERE id = ?", (note_id,))
    row = cursor.fetchone()
    conn.close()

    if row:
        return {
            "id": row["id"],
            "title": row["title"],
            "content": row["content"],
            "is_pinned": bool(row["is_pinned"]),
            "is_archived": bool(row["is_archived"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    return {
        "id": note_id,
        "title": title,
        "content": content,
        "is_pinned": is_pinned,
        "is_archived": is_archived,
        "created_at": c_at,
        "updated_at": u_at,
    }


def get_note(note_id: str, include_deleted: bool = False) -> Optional[dict]:
    conn = get_connection()
    cursor = conn.cursor()
    if include_deleted:
        cursor.execute("SELECT * FROM notes WHERE id = ?", (note_id,))
    else:
        cursor.execute("SELECT * FROM notes WHERE id = ? AND (deleted_at IS NULL)", (note_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "content": row["content"],
        "is_pinned": bool(row["is_pinned"]),
        "is_archived": bool(row["is_archived"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_notes(include_archived: bool = True, limit: int = 100) -> list[dict]:
    conn = get_connection()
    cursor = conn.cursor()
    if include_archived:
        cursor.execute("""
            SELECT * FROM notes
            WHERE (deleted_at IS NULL)
            ORDER BY is_pinned DESC, updated_at DESC
            LIMIT ?
        """, (limit,))
    else:
        cursor.execute("""
            SELECT * FROM notes
            WHERE is_archived = 0 AND (deleted_at IS NULL)
            ORDER BY is_pinned DESC, updated_at DESC
            LIMIT ?
        """, (limit,))
    rows = cursor.fetchall()
    conn.close()
    return [
        {
            "id": r["id"],
            "title": r["title"],
            "content": r["content"],
            "is_pinned": bool(r["is_pinned"]),
            "is_archived": bool(r["is_archived"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


def delete_note(note_id: str) -> bool:
    conn = get_connection()
    cursor = conn.cursor()
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor.execute("""
        UPDATE notes
        SET deleted_at = ?, updated_at = ?, version = COALESCE(version, 1) + 1
        WHERE id = ? AND deleted_at IS NULL
    """, (now_iso, now_iso, note_id))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted
    conn.close()
    return deleted

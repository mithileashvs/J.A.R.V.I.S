"""
JARVIS reminders — real storage, real natural-language time parsing,
real delivery. This did not exist at all before: "create a reminder"
and "what reminders do I have?" had nowhere real to go and were
misrouted into study planning. This module is the actual capability;
main.py's REMINDER intent branch is the conversational front door to
it, and proactive_engine.py's _check_reminders is what actually
delivers a reminder when it comes due (JARVIS is a long-running local
backend process — see main.py's lifespan/ProactiveEngine wiring — so a
reminder can be delivered as a live notification while the app is
open, not just answered on request).

Persistence reuses memory.py's existing SQLite connection/DB_PATH
(memory.get_connection()) rather than opening a second database file,
so it automatically follows the same JARVIS_DB_PATH test-isolation
memory.py and project_memory.py already use — a new, separate DB_PATH
constant here would silently bypass that.

Reminders are NOT session-scoped: this is a single local user's
personal assistant (Section-level design already assumed throughout
this codebase — project memory, security state, etc. are all global,
not per-session), so a reminder created from a voice session and one
created from the text UI both surface in the same "what reminders do
I have?" list, matching how a real assistant behaves.

Due times are stored as UTC ISO-8601 (unambiguous, sortable, safe to
compare against "now" regardless of server timezone); free-text
parsing (parse_due_time) is anchored to Asia/Kolkata, the same local
timezone main.py's _build_system_prompt already uses for "what time is
it" purposes, so "10 AM" means the same 10 AM everywhere in this app.
"""

import re
import sqlite3
import logging
import asyncio
from datetime import datetime, timedelta, timezone
from typing import Optional, Callable

import pytz

logger = logging.getLogger("jarvis-reminders")

LOCAL_TZ = pytz.timezone("Asia/Kolkata")

STATUS_PENDING = "PENDING"
STATUS_DELIVERED = "DELIVERED"
STATUS_CANCELLED = "CANCELLED"

# ── Scheduler wake event hooks (Task T1) ───────────────────────────
_WAKE_EVENT: Optional[asyncio.Event] = None
_WAKE_CALLBACKS: list[Callable[[], None]] = []


def set_wake_event(event: Optional[asyncio.Event]) -> None:
    global _WAKE_EVENT
    _WAKE_EVENT = event


def register_wake_callback(cb: Callable[[], None]) -> None:
    if cb not in _WAKE_CALLBACKS:
        _WAKE_CALLBACKS.append(cb)


def notify_schedule_changed() -> None:
    """Notify due-time scheduler loop that due times or pending reminders have changed."""
    global _WAKE_EVENT
    if _WAKE_EVENT is not None:
        try:
            loop = getattr(_WAKE_EVENT, "_loop", None)
            if loop and loop.is_running():
                loop.call_soon_threadsafe(_WAKE_EVENT.set)
            else:
                _WAKE_EVENT.set()
        except Exception:
            pass
    for cb in list(_WAKE_CALLBACKS):
        try:
            cb()
        except Exception:
            pass


def init_reminders_db(conn: Optional[sqlite3.Connection] = None) -> None:
    close_after = False
    if conn is None:
        import memory
        conn = memory.get_connection()
        close_after = True
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reminders (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id     TEXT    NOT NULL,
            text           TEXT    NOT NULL,
            due_at         TEXT    NOT NULL,
            created_at     TEXT    NOT NULL,
            status         TEXT    NOT NULL DEFAULT 'PENDING',
            delivered_at   TEXT
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_reminders_status_due ON reminders(status, due_at)")

    # Safely migrate schema for Android companion synchronization (DEF-SYNC-01 & Phase 4 Task 3)
    cursor.execute("PRAGMA table_info(reminders)")
    cols = [r[1] for r in cursor.fetchall()]
    if "client_id" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN client_id TEXT")
    if "updated_at" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN updated_at TEXT")
    if "details" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN details TEXT")
    if "recurrence" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN recurrence TEXT")
    if "kind" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN kind TEXT DEFAULT 'reminder'")
    if "snoozed_until" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN snoozed_until TEXT")
    if "dismissed_at" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN dismissed_at TEXT")
    if "completed_at" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN completed_at TEXT")
    if "deleted_at" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN deleted_at TEXT")
    if "version" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN version INTEGER DEFAULT 1")
    if "origin_device" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN origin_device TEXT DEFAULT 'laptop'")
    if "delivered_by" not in cols:
        cursor.execute("ALTER TABLE reminders ADD COLUMN delivered_by TEXT")

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_reminders_client_id ON reminders(client_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_reminders_kind ON reminders(kind)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_reminders_updated_at ON reminders(updated_at)")
    conn.commit()
    if close_after:
        conn.close()


def _get_reminders_conn() -> sqlite3.Connection:
    import memory
    conn = memory.get_connection()
    init_reminders_db(conn)
    return conn


# ── Natural-language due-time parsing ───────────────────────────────
#
# Deliberately conservative: returns None (never guesses) whenever the
# time is genuinely ambiguous, so the caller can ask a clarifying
# question instead of silently scheduling the wrong thing — creating a
# reminder for the wrong time is worse than not creating one at all.

_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}

_REL_RE = re.compile(r"\bin\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|days?)\b", re.IGNORECASE)
_TIME_RE = re.compile(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?", re.IGNORECASE)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_TODAY_RE = re.compile(r"\b(today|tonight)\b", re.IGNORECASE)
_WEEKDAY_RE = re.compile(
    r"\b(next\s+)?(" + "|".join(_WEEKDAYS.keys()) + r")\b", re.IGNORECASE,
)


def _local_now() -> datetime:
    return datetime.now(LOCAL_TZ)


def parse_due_time(text: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """
    Parse a due time from free text. Returns a timezone-aware UTC
    datetime, or None if no unambiguous time could be found — callers
    MUST treat None as "ask the user", never as "default to something
    reasonable".

    Handles:
    - "in N minutes/hours/days"
    - "tomorrow at 10am" / "today at 5:30pm" / "tonight at 9"
    - "next monday at 2pm" / "on friday at noon"-style (bare weekday)
    - a bare "at 10 AM" with no day named — resolves to today if that
      time hasn't passed yet, else tomorrow (the ordinary reading of
      "remind me at 10am" said in the afternoon)

    Does NOT guess AM/PM: "at 5" with no am/pm and no 24-hour-unambiguous
    hour (i.e. 1-12 with nothing to disambiguate) returns None.
    """
    now = now or _local_now()
    if now.tzinfo is None:
        now = LOCAL_TZ.localize(now)

    rel_match = _REL_RE.search(text)
    if rel_match:
        amount = int(rel_match.group(1))
        unit = rel_match.group(2).lower()
        if unit.startswith("min"):
            delta = timedelta(minutes=amount)
        elif unit.startswith(("hour", "hr")):
            delta = timedelta(hours=amount)
        else:
            delta = timedelta(days=amount)
        return (now + delta).astimezone(pytz.utc)

    time_match = _TIME_RE.search(text)
    if not time_match:
        return None  # no time at all — nothing to schedule against

    hour = int(time_match.group(1))
    minute = int(time_match.group(2) or 0)
    ampm_raw = (time_match.group(3) or "").replace(".", "").lower()
    if not (0 <= hour <= 23) or not (0 <= minute <= 59):
        return None

    if ampm_raw == "pm":
        if hour > 12:
            return None  # "15 pm" — contradictory, don't guess
        if hour != 12:
            hour += 12
    elif ampm_raw == "am":
        if hour > 12:
            return None  # "15 am" — contradictory
        if hour == 12:
            hour = 0
    else:
        # No am/pm given. Only unambiguous if hour is already in
        # 24-hour form (13-23, or exactly 0) — a bare "at 5" or "at 11"
        # is genuinely ambiguous and must not be guessed.
        if 1 <= hour <= 12:
            return None

    target_date = now.date()
    explicit_day = False

    if _TOMORROW_RE.search(text):
        target_date = target_date + timedelta(days=1)
        explicit_day = True
    else:
        weekday_match = _WEEKDAY_RE.search(text)
        if weekday_match:
            explicit_day = True
            wants_next_week = bool(weekday_match.group(1))
            target_weekday = _WEEKDAYS[weekday_match.group(2).lower()]
            days_ahead = (target_weekday - now.weekday()) % 7
            if days_ahead == 0 and (wants_next_week or _combine(target_date, hour, minute) <= now):
                days_ahead = 7
            elif wants_next_week and days_ahead < 7:
                days_ahead += 7
            target_date = target_date + timedelta(days=days_ahead)
        elif _TODAY_RE.search(text):
            explicit_day = True  # today, as-is

    candidate = _combine(target_date, hour, minute)
    if not explicit_day and candidate <= now:
        # No day named and the time has already passed today — the
        # ordinary reading of "remind me at 10am" said at 3pm is
        # tomorrow morning, not "immediately" or "a year from now".
        candidate = _combine(target_date + timedelta(days=1), hour, minute)

    return candidate.astimezone(pytz.utc)


def _combine(date_part, hour: int, minute: int) -> datetime:
    naive = datetime(date_part.year, date_part.month, date_part.day, hour, minute)
    return LOCAL_TZ.localize(naive)


_LEAD_IN_RE = re.compile(
    r"^\s*(please\s+)?(remind me to|remind me|set (a |an )?reminder to|"
    r"set (a |an )?reminder|create (a |an )?reminder to|create (a |an )?reminder for|"
    r"create (a |an )?reminder|add (a |an )?reminder to|add (a |an )?reminder)\b\s*",
    re.IGNORECASE,
)


def extract_reminder_text(message: str) -> str:
    """
    Strip the lead-in phrase ("remind me to", "create a reminder to")
    and the time expression itself, leaving just what the reminder is
    actually about. Returns "" (not the original message) when
    nothing but the lead-in/time phrase was present — main.py's
    REMINDER branch treats that as "the user didn't say what to be
    reminded about" and asks, rather than silently creating a
    reminder whose text is just a restatement of when it fires.
    """
    text = _LEAD_IN_RE.sub("", message).strip()
    text = _REL_RE.sub("", text)
    text = _TIME_RE.sub("", text)
    text = _TOMORROW_RE.sub("", text)
    text = _TODAY_RE.sub("", text)
    text = _WEEKDAY_RE.sub("", text)
    text = re.sub(r"^\s*(to|for|that)\b\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,.-")
    return text


# ── CRUD ─────────────────────────────────────────────────────────────

def _format_reminder_dict(r: dict) -> dict:
    status = r.get("status", STATUS_PENDING)
    is_completed = (status == STATUS_DELIVERED or status == "COMPLETED")
    return {
        "id": r.get("id"),
        "client_id": r.get("client_id") or str(r.get("id")),
        "session_id": r.get("session_id", "general"),
        "text": r.get("text", ""),
        "title": r.get("text", ""),
        "due_at": r.get("due_at", ""),
        "dueTime": r.get("due_at", ""),
        "created_at": r.get("created_at", ""),
        "updated_at": r.get("updated_at") or r.get("created_at", ""),
        "status": status,
        "isCompleted": is_completed,
        "details": r.get("details") or "",
        "recurrence": r.get("recurrence") or "none",
        "delivered_at": r.get("delivered_at"),
        "kind": r.get("kind") or "reminder",
        "snoozed_until": r.get("snoozed_until"),
        "dismissed_at": r.get("dismissed_at"),
        "completed_at": r.get("completed_at"),
        "deleted_at": r.get("deleted_at"),
        "version": r.get("version", 1),
        "origin_device": r.get("origin_device") or "laptop",
        "delivered_by": r.get("delivered_by"),
    }


def create_reminder(
    session_id: str,
    text: str,
    due_at: datetime,
    client_id: Optional[str] = None,
    details: Optional[str] = None,
    recurrence: Optional[str] = None,
    origin_device: str = "laptop",
    kind: str = "reminder",
) -> dict:
    if due_at.tzinfo is None:
        due_at = pytz.utc.localize(due_at)
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    due_iso = due_at.astimezone(pytz.utc).isoformat()
    now_iso = datetime.now(pytz.utc).isoformat()

    # Deduplicate: if an identical pending reminder already exists, return it (DEF-REM-01)
    if client_id:
        existing = cursor.execute(
            "SELECT * FROM reminders WHERE client_id = ? AND status != ? AND deleted_at IS NULL",
            (str(client_id), STATUS_CANCELLED),
        ).fetchone()
        if existing:
            conn.close()
            return _format_reminder_dict(dict(existing))

    existing = cursor.execute(
        "SELECT * FROM reminders WHERE text = ? AND due_at = ? AND status = ? AND deleted_at IS NULL",
        (text, due_iso, STATUS_PENDING),
    ).fetchone()
    if existing:
        conn.close()
        return _format_reminder_dict(dict(existing))

    cursor.execute(
        "INSERT INTO reminders (session_id, text, due_at, created_at, status, client_id, updated_at, details, recurrence, kind, origin_device, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
        (session_id, text, due_iso, now_iso, STATUS_PENDING, str(client_id) if client_id else None, now_iso, details or "", recurrence or "none", kind, origin_device),
    )
    conn.commit()
    reminder_id = cursor.lastrowid
    row = cursor.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
    conn.close()
    notify_schedule_changed()
    return _format_reminder_dict(dict(row))


def create_timer(
    duration_seconds: int,
    label: str = "Timer",
    origin_device: str = "laptop",
    session_id: str = "default",
) -> dict:
    """Create a persistent timer expiring in duration_seconds."""
    now_dt = datetime.now(pytz.utc)
    due_dt = now_dt + timedelta(seconds=max(1, int(duration_seconds)))
    now_iso = now_dt.isoformat()
    due_iso = due_dt.isoformat()

    conn = _get_reminders_conn()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO reminders (
            session_id, text, due_at, created_at, status, kind, origin_device, updated_at, version
        ) VALUES (?, ?, ?, ?, ?, 'timer', ?, ?, 1)
    """, (session_id, label, due_iso, now_iso, STATUS_PENDING, origin_device, now_iso))
    conn.commit()
    timer_id = cursor.lastrowid
    row = cursor.execute("SELECT * FROM reminders WHERE id = ?", (timer_id,)).fetchone()
    conn.close()
    notify_schedule_changed()
    return _format_reminder_dict(dict(row))


def cancel_timer(timer_id: int | str) -> bool:
    """Cancel a timer by id or client_id."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    now_iso = datetime.now(pytz.utc).isoformat()
    changed = False
    if isinstance(timer_id, int) or (isinstance(timer_id, str) and timer_id.isdigit()):
        cursor.execute("""
            UPDATE reminders
            SET status = ?, deleted_at = ?, updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE id = ? AND kind = 'timer' AND status = ?
        """, (STATUS_CANCELLED, now_iso, now_iso, int(timer_id), STATUS_PENDING))
        changed = cursor.rowcount > 0
    if not changed and isinstance(timer_id, str):
        cursor.execute("""
            UPDATE reminders
            SET status = ?, deleted_at = ?, updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE client_id = ? AND kind = 'timer' AND status = ?
        """, (STATUS_CANCELLED, now_iso, now_iso, timer_id, STATUS_PENDING))
        changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    if changed:
        notify_schedule_changed()
    return changed


def cancel_active_timer() -> Optional[dict]:
    """Find and cancel the earliest pending timer."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    row = cursor.execute("""
        SELECT * FROM reminders
        WHERE kind = 'timer' AND status = ? AND deleted_at IS NULL
        ORDER BY due_at ASC LIMIT 1
    """, (STATUS_PENDING,)).fetchone()
    if not row:
        conn.close()
        return None
    now_iso = datetime.now(pytz.utc).isoformat()
    cursor.execute("""
        UPDATE reminders
        SET status = ?, deleted_at = ?, updated_at = ?, version = COALESCE(version, 1) + 1
        WHERE id = ?
    """, (STATUS_CANCELLED, now_iso, now_iso, row["id"]))
    conn.commit()
    conn.close()
    return _format_reminder_dict(dict(row))


def snooze(reminder_id: int | str, minutes: int = 10) -> Optional[dict]:
    """Snooze a reminder or timer by a given number of minutes."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    now_dt = datetime.now(pytz.utc)
    snooze_dt = now_dt + timedelta(minutes=max(1, int(minutes)))
    now_iso = now_dt.isoformat()
    snooze_iso = snooze_dt.isoformat()

    row = None
    if isinstance(reminder_id, int) or (isinstance(reminder_id, str) and reminder_id.isdigit()):
        cursor.execute("""
            UPDATE reminders
            SET snoozed_until = ?, status = ?, updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE id = ? AND deleted_at IS NULL
        """, (snooze_iso, STATUS_PENDING, now_iso, int(reminder_id)))
        if cursor.rowcount > 0:
            row = cursor.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
    if not row and isinstance(reminder_id, str):
        cursor.execute("""
            UPDATE reminders
            SET snoozed_until = ?, status = ?, updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE client_id = ? AND deleted_at IS NULL
        """, (snooze_iso, STATUS_PENDING, now_iso, reminder_id))
        if cursor.rowcount > 0:
            row = cursor.execute("SELECT * FROM reminders WHERE client_id = ?", (reminder_id,)).fetchone()
    conn.commit()
    conn.close()
    if row:
        notify_schedule_changed()
    return _format_reminder_dict(dict(row)) if row else None


def snooze_latest(minutes: int = 10) -> Optional[dict]:
    """Find and snooze the most relevant recent reminder or timer."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    row = cursor.execute("""
        SELECT * FROM reminders
        WHERE deleted_at IS NULL AND dismissed_at IS NULL AND completed_at IS NULL
        ORDER BY COALESCE(delivered_at, updated_at, created_at) DESC LIMIT 1
    """).fetchone()
    conn.close()
    if not row:
        return None
    return snooze(row["id"], minutes=minutes)


def dismiss(reminder_id: int | str) -> Optional[dict]:
    """Dismiss a reminder or timer so it will never fire again."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    now_iso = datetime.now(pytz.utc).isoformat()
    row = None
    if isinstance(reminder_id, int) or (isinstance(reminder_id, str) and reminder_id.isdigit()):
        cursor.execute("""
            UPDATE reminders
            SET dismissed_at = ?, status = 'DISMISSED', updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE id = ? AND deleted_at IS NULL
        """, (now_iso, now_iso, int(reminder_id)))
        if cursor.rowcount > 0:
            row = cursor.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
    if not row and isinstance(reminder_id, str):
        cursor.execute("""
            UPDATE reminders
            SET dismissed_at = ?, status = 'DISMISSED', updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE client_id = ? AND deleted_at IS NULL
        """, (now_iso, now_iso, reminder_id))
        if cursor.rowcount > 0:
            row = cursor.execute("SELECT * FROM reminders WHERE client_id = ?", (reminder_id,)).fetchone()
    conn.commit()
    conn.close()
    if row:
        notify_schedule_changed()
    return _format_reminder_dict(dict(row)) if row else None


def dismiss_latest() -> Optional[dict]:
    """Find and dismiss the most recent active or delivered reminder/timer."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    row = cursor.execute("""
        SELECT * FROM reminders
        WHERE deleted_at IS NULL AND status IN (?, ?)
        ORDER BY COALESCE(delivered_at, updated_at, created_at) DESC LIMIT 1
    """, (STATUS_PENDING, STATUS_DELIVERED)).fetchone()
    conn.close()
    if not row:
        return None
    return dismiss(row["id"])


def complete(reminder_id: int | str) -> Optional[dict]:
    """Mark a reminder or timer completed."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    now_iso = datetime.now(pytz.utc).isoformat()
    row = None
    if isinstance(reminder_id, int) or (isinstance(reminder_id, str) and reminder_id.isdigit()):
        cursor.execute("""
            UPDATE reminders
            SET completed_at = ?, status = 'COMPLETED', updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE id = ? AND deleted_at IS NULL
        """, (now_iso, now_iso, int(reminder_id)))
        if cursor.rowcount > 0:
            row = cursor.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
    if not row and isinstance(reminder_id, str):
        cursor.execute("""
            UPDATE reminders
            SET completed_at = ?, status = 'COMPLETED', updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE client_id = ? AND deleted_at IS NULL
        """, (now_iso, now_iso, reminder_id))
        if cursor.rowcount > 0:
            row = cursor.execute("SELECT * FROM reminders WHERE client_id = ?", (reminder_id,)).fetchone()
    conn.commit()
    conn.close()
    if row:
        notify_schedule_changed()
    return _format_reminder_dict(dict(row)) if row else None


def get_reminders(
    status: Optional[str] = STATUS_PENDING,
    limit: int = 50,
    kind: Optional[str] = None,
) -> list[dict]:
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    if status and kind:
        rows = cursor.execute(
            "SELECT * FROM reminders WHERE status = ? AND kind = ? AND deleted_at IS NULL ORDER BY due_at ASC LIMIT ?",
            (status, kind, limit),
        ).fetchall()
    elif status:
        rows = cursor.execute(
            "SELECT * FROM reminders WHERE status = ? AND deleted_at IS NULL ORDER BY due_at ASC LIMIT ?",
            (status, limit),
        ).fetchall()
    elif kind:
        rows = cursor.execute(
            "SELECT * FROM reminders WHERE kind = ? AND deleted_at IS NULL ORDER BY due_at ASC LIMIT ?",
            (kind, limit),
        ).fetchall()
    else:
        rows = cursor.execute(
            "SELECT * FROM reminders WHERE deleted_at IS NULL ORDER BY due_at ASC LIMIT ?", (limit,),
        ).fetchall()
    conn.close()
    return [_format_reminder_dict(dict(r)) for r in rows]


def get_reminder(reminder_id: int | str) -> Optional[dict]:
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    row = None
    if isinstance(reminder_id, int) or (isinstance(reminder_id, str) and reminder_id.isdigit()):
        row = cursor.execute("SELECT * FROM reminders WHERE id = ? AND deleted_at IS NULL", (int(reminder_id),)).fetchone()
    if not row and isinstance(reminder_id, str):
        row = cursor.execute("SELECT * FROM reminders WHERE client_id = ? AND deleted_at IS NULL", (reminder_id,)).fetchone()
    conn.close()
    return _format_reminder_dict(dict(row)) if row else None


def delete_reminder(reminder_id: int | str) -> bool:
    """Soft-delete a reminder or timer by setting deleted_at tombstone."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    changed = False
    now_iso = datetime.now(pytz.utc).isoformat()
    if isinstance(reminder_id, int) or (isinstance(reminder_id, str) and reminder_id.isdigit()):
        cursor.execute("""
            UPDATE reminders
            SET deleted_at = ?, status = 'CANCELLED', updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE id = ? AND deleted_at IS NULL
        """, (now_iso, now_iso, int(reminder_id)))
        changed = cursor.rowcount > 0
    if not changed and isinstance(reminder_id, str):
        cursor.execute("""
            UPDATE reminders
            SET deleted_at = ?, status = 'CANCELLED', updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE client_id = ? AND deleted_at IS NULL
        """, (now_iso, now_iso, reminder_id))
        changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    if changed:
        notify_schedule_changed()
    return changed


def upsert_reminders_batch(reminders_list: list[dict], session_id: str = "companion-sync") -> list[dict]:
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    synced = []
    now_iso = datetime.now(pytz.utc).isoformat()

    for item in reminders_list:
        client_id = item.get("id") or item.get("client_id")
        text = item.get("title") or item.get("text") or "Reminder"
        due_at = item.get("dueTime") or item.get("due_at") or now_iso
        created_at = item.get("createdAt") or item.get("created_at") or now_iso
        updated_at = item.get("updated_at") or item.get("createdAt") or now_iso
        details = item.get("details", "")
        recurrence = item.get("recurrence", "none")
        is_completed = item.get("isCompleted", False)
        status = STATUS_DELIVERED if is_completed else item.get("status", STATUS_PENDING)

        # Check by client_id first, then by text + due_at
        existing = None
        if client_id:
            existing = cursor.execute(
                "SELECT * FROM reminders WHERE client_id = ?",
                (str(client_id),),
            ).fetchone()
        if not existing:
            existing = cursor.execute(
                "SELECT * FROM reminders WHERE text = ? AND due_at = ?",
                (text, due_at),
            ).fetchone()

        if existing:
            r_id = existing["id"]
            cursor.execute(
                "UPDATE reminders SET text = ?, due_at = ?, status = ?, updated_at = ?, details = ?, recurrence = ?, client_id = ? WHERE id = ?",
                (text, due_at, status, updated_at, details, recurrence, str(client_id) if client_id else existing["client_id"], r_id),
            )
            synced.append({
                "id": r_id,
                "client_id": str(client_id) if client_id else str(r_id),
                "text": text,
                "title": text,
                "due_at": due_at,
                "dueTime": due_at,
                "status": status,
                "isCompleted": is_completed,
                "created_at": existing["created_at"],
                "updated_at": updated_at,
                "details": details,
                "recurrence": recurrence,
            })
        else:
            cursor.execute(
                "INSERT INTO reminders (session_id, text, due_at, created_at, status, client_id, updated_at, details, recurrence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, text, due_at, created_at, status, str(client_id) if client_id else None, updated_at, details, recurrence),
            )
            r_id = cursor.lastrowid
            synced.append({
                "id": r_id,
                "client_id": str(client_id) if client_id else str(r_id),
                "text": text,
                "title": text,
                "due_at": due_at,
                "dueTime": due_at,
                "status": status,
                "isCompleted": is_completed,
                "created_at": created_at,
                "updated_at": updated_at,
                "details": details,
                "recurrence": recurrence,
            })

    conn.commit()
    conn.close()
    if synced:
        notify_schedule_changed()
    return synced



def get_earliest_pending_due_time() -> Optional[str]:
    """Return the earliest effective due_at ISO string among all pending reminders/timers."""
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    row = cursor.execute("""
        SELECT MIN(COALESCE(snoozed_until, due_at)) as earliest_due
        FROM reminders
        WHERE status = ?
          AND deleted_at IS NULL
          AND dismissed_at IS NULL
          AND completed_at IS NULL
    """, (STATUS_PENDING,)).fetchone()
    conn.close()
    if row and row["earliest_due"]:
        return row["earliest_due"]
    return None


def claim_due_reminders(now: Optional[datetime] = None, delivered_by: str = "laptop") -> list[dict]:
    """
    Transactionally claim due undelivered reminders and timers.
    Within an immediate SQLite transaction, finds pending rows where due_at <= now
    and atomically transitions their status to 'DELIVERED', returning only the rows claimed.
    Any concurrent racer gets rowcount == 0 and receives nothing, guaranteeing zero double deliveries.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_iso = now.astimezone(timezone.utc).isoformat()

    conn = _get_reminders_conn()
    cursor = conn.cursor()
    claimed = []
    try:
        cursor.execute("BEGIN IMMEDIATE")
        rows = cursor.execute("""
            SELECT * FROM reminders
            WHERE status = ?
              AND deleted_at IS NULL
              AND dismissed_at IS NULL
              AND completed_at IS NULL
              AND due_at <= ?
              AND (snoozed_until IS NULL OR snoozed_until <= ?)
            ORDER BY due_at ASC
        """, (STATUS_PENDING, now_iso, now_iso)).fetchall()

        for row in rows:
            cursor.execute("""
                UPDATE reminders
                SET status = ?, delivered_at = ?, delivered_by = ?, updated_at = ?, version = COALESCE(version, 1) + 1
                WHERE id = ? AND status = ?
            """, (STATUS_DELIVERED, now_iso, delivered_by, now_iso, row["id"], STATUS_PENDING))
            if cursor.rowcount > 0:
                claimed.append(_format_reminder_dict(dict(row)))
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"[reminders] error in claim_due_reminders: {e}")
    finally:
        conn.close()
    return claimed


def claim_missed_offline_reminders(startup_time: Optional[datetime] = None, delivered_by: str = "laptop") -> list[dict]:
    """
    Transactionally claim overdue reminders that should have fired while offline.
    Atomically marks them DELIVERED and returns them once.
    """
    now = startup_time or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_iso = now.astimezone(timezone.utc).isoformat()

    conn = _get_reminders_conn()
    cursor = conn.cursor()
    claimed = []
    try:
        cursor.execute("BEGIN IMMEDIATE")
        rows = cursor.execute("""
            SELECT * FROM reminders
            WHERE status = ?
              AND deleted_at IS NULL
              AND dismissed_at IS NULL
              AND completed_at IS NULL
              AND due_at < ?
              AND delivered_at IS NULL
            ORDER BY due_at ASC
        """, (STATUS_PENDING, now_iso)).fetchall()

        for row in rows:
            cursor.execute("""
                UPDATE reminders
                SET status = ?, delivered_at = ?, delivered_by = ?, updated_at = ?, version = COALESCE(version, 1) + 1
                WHERE id = ? AND status = ?
            """, (STATUS_DELIVERED, now_iso, delivered_by, now_iso, row["id"], STATUS_PENDING))
            if cursor.rowcount > 0:
                claimed.append(_format_reminder_dict(dict(row)))
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"[reminders] error in claim_missed_offline_reminders: {e}")
    finally:
        conn.close()
    return claimed


def get_due_undelivered_reminders(now: Optional[datetime] = None) -> list[dict]:
    """Reminders and timers whose due_at has passed and haven't been delivered,
    respecting snooze, dismissal, and cancellation."""
    now = now or datetime.now(pytz.utc)
    now_iso = now.astimezone(pytz.utc).isoformat()
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    rows = cursor.execute("""
        SELECT * FROM reminders
        WHERE status = ?
          AND deleted_at IS NULL
          AND dismissed_at IS NULL
          AND completed_at IS NULL
          AND due_at <= ?
          AND (snoozed_until IS NULL OR snoozed_until <= ?)
        ORDER BY due_at ASC
    """, (STATUS_PENDING, now_iso, now_iso)).fetchall()
    conn.close()
    return [_format_reminder_dict(dict(r)) for r in rows]


def get_missed_offline_reminders(startup_time: Optional[datetime] = None) -> list[dict]:
    """Overdue items that should have fired while the backend was offline."""
    now = startup_time or datetime.now(pytz.utc)
    now_iso = now.astimezone(pytz.utc).isoformat()
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    rows = cursor.execute("""
        SELECT * FROM reminders
        WHERE status = ?
          AND deleted_at IS NULL
          AND dismissed_at IS NULL
          AND completed_at IS NULL
          AND due_at < ?
          AND delivered_at IS NULL
        ORDER BY due_at ASC
    """, (STATUS_PENDING, now_iso)).fetchall()
    conn.close()
    return [_format_reminder_dict(dict(r)) for r in rows]


def mark_delivered(reminder_id: int | str, delivered_by: Optional[str] = None) -> None:
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    now_iso = datetime.now(pytz.utc).isoformat()
    deliv = delivered_by or "laptop"
    if isinstance(reminder_id, int) or (isinstance(reminder_id, str) and reminder_id.isdigit()):
        cursor.execute(
            "UPDATE reminders SET status = ?, delivered_at = ?, delivered_by = ?, updated_at = ?, version = COALESCE(version, 1) + 1 WHERE id = ?",
            (STATUS_DELIVERED, now_iso, deliv, now_iso, int(reminder_id)),
        )
    elif isinstance(reminder_id, str):
        cursor.execute(
            "UPDATE reminders SET status = ?, delivered_at = ?, delivered_by = ?, updated_at = ?, version = COALESCE(version, 1) + 1 WHERE client_id = ?",
            (STATUS_DELIVERED, now_iso, deliv, now_iso, reminder_id),
        )
    conn.commit()
    conn.close()


def cancel_reminder(reminder_id: int | str) -> bool:
    conn = _get_reminders_conn()
    cursor = conn.cursor()
    now_iso = datetime.now(pytz.utc).isoformat()
    changed = False
    if isinstance(reminder_id, int) or (isinstance(reminder_id, str) and reminder_id.isdigit()):
        cursor.execute(
            "UPDATE reminders SET status = ?, deleted_at = ?, updated_at = ?, version = COALESCE(version, 1) + 1 WHERE id = ? AND status = ?",
            (STATUS_CANCELLED, now_iso, now_iso, int(reminder_id), STATUS_PENDING),
        )
        changed = cursor.rowcount > 0
    if not changed and isinstance(reminder_id, str):
        cursor.execute(
            "UPDATE reminders SET status = ?, deleted_at = ?, updated_at = ?, version = COALESCE(version, 1) + 1 WHERE client_id = ? AND status = ?",
            (STATUS_CANCELLED, now_iso, now_iso, reminder_id, STATUS_PENDING),
        )
        changed = cursor.rowcount > 0
    conn.commit()
    conn.close()
    if changed:
        notify_schedule_changed()
    return changed


def find_pending_by_text(query: str) -> list[dict]:
    """Substring match against pending reminders' text — used for
    "cancel my reminder about X" where the user refers to it by
    content, not by ID (the ID is never shown to a human)."""
    query_lower = query.lower().strip()
    if not query_lower:
        return []
    return [r for r in get_reminders(STATUS_PENDING, limit=200) if query_lower in r["text"].lower()]


def format_due_local(due_at_iso: str) -> str:
    try:
        dt = datetime.fromisoformat(due_at_iso)
        if dt.tzinfo is None:
            dt = pytz.utc.localize(dt)
        return dt.astimezone(LOCAL_TZ).strftime("%A, %d %B %Y at %I:%M %p")
    except ValueError:
        return due_at_iso

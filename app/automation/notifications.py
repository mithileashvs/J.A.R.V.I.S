"""
JARVIS Notifications Module.
Provides persistent SQLite-backed notifications storage, unread tracking,
clearing, and WebSocket broadcast dispatching for the J.A.R.V.I.S. HUD dashboard.
"""

import uuid
import logging
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import List, Dict, Any

logger = logging.getLogger("jarvis-notifications")

VALID_TYPES = ("info", "warning", "error", "success")


@dataclass
class Notification:
    id: str
    title: str
    message: str
    type: str
    is_read: int
    source: str
    created_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def init_notifications_db() -> None:
    """Initializes the notifications SQLite table."""
    import memory
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id          TEXT PRIMARY KEY,
            title       TEXT NOT NULL,
            message     TEXT NOT NULL,
            type        TEXT NOT NULL DEFAULT 'info',
            is_read     INTEGER NOT NULL DEFAULT 0,
            source      TEXT DEFAULT 'system',
            created_at  TEXT NOT NULL
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notifications_read ON notifications(is_read)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at)")
    conn.commit()
    conn.close()


def create_notification(
    title: str,
    message: str,
    notif_type: str = "info",
    source: str = "system",
) -> Notification:
    """Creates and persists a new notification."""
    init_notifications_db()
    import memory
    clean_title = title.strip()
    clean_msg = message.strip()
    ntype = notif_type.lower() if notif_type and notif_type.lower() in VALID_TYPES else "info"
    now = datetime.now(timezone.utc).isoformat()
    notif_id = f"notif_{uuid.uuid4().hex[:8]}"

    notif = Notification(
        id=notif_id,
        title=clean_title,
        message=clean_msg,
        type=ntype,
        is_read=0,
        source=source,
        created_at=now,
    )

    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO notifications (id, title, message, type, is_read, source, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (notif.id, notif.title, notif.message, notif.type, notif.is_read, notif.source, notif.created_at),
    )
    conn.commit()
    conn.close()
    logger.info(f"[notifications] Created notification '{notif.id}': {notif.title} ({notif.type})")
    return notif


def list_notifications(unread_only: bool = False, limit: int = 50) -> List[Notification]:
    """Retrieves notifications ordered by creation time descending."""
    init_notifications_db()
    import memory
    conn = memory.get_connection()
    cursor = conn.cursor()

    if unread_only:
        cursor.execute(
            """
            SELECT id, title, message, type, is_read, source, created_at
            FROM notifications
            WHERE is_read = 0
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        )
    else:
        cursor.execute(
            """
            SELECT id, title, message, type, is_read, source, created_at
            FROM notifications
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        )

    rows = cursor.fetchall()
    conn.close()

    notifs = []
    for r in rows:
        notifs.append(
            Notification(
                id=r[0],
                title=r[1],
                message=r[2] or "",
                type=r[3] or "info",
                is_read=int(r[4] or 0),
                source=r[5] or "system",
                created_at=r[6],
            )
        )
    return notifs


def mark_as_read(notif_id: str) -> bool:
    """Marks a notification as read."""
    init_notifications_db()
    import memory
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notif_id,))
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def mark_all_read() -> int:
    """Marks all notifications as read."""
    init_notifications_db()
    import memory
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0")
    count = cursor.rowcount
    conn.commit()
    conn.close()
    return count


def clear_all_notifications() -> int:
    """Deletes all notifications from storage."""
    init_notifications_db()
    import memory
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM notifications")
    count = cursor.rowcount
    conn.commit()
    conn.close()
    logger.info(f"[notifications] Cleared {count} notifications.")
    return count


def delete_notification(notif_id: str) -> bool:
    """Deletes a single notification by ID."""
    init_notifications_db()
    import memory
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM notifications WHERE id = ?", (notif_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted

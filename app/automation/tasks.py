"""
JARVIS Tasks Management Module.
Provides persistent SQLite-backed task storage, priority tracking, progress updates,
and natural-language task creation/querying for the J.A.R.V.I.S. HUD dashboard and chat.
"""

import re
import uuid
import logging
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

logger = logging.getLogger("jarvis-tasks")

VALID_PRIORITIES = ("low", "medium", "high", "urgent")
VALID_STATUSES = ("pending", "in_progress", "completed", "failed", "cancelled")


@dataclass
class Task:
    id: str
    title: str
    description: str
    priority: str
    status: str
    progress: int
    due_date: Optional[str]
    category: str
    created_at: str
    updated_at: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def init_tasks_db() -> None:
    """Initializes the tasks SQLite table using the shared connection."""
    import memory
    conn = memory.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id          TEXT PRIMARY KEY,
                title       TEXT NOT NULL,
                description TEXT DEFAULT '',
                priority    TEXT NOT NULL DEFAULT 'medium',
                status      TEXT NOT NULL DEFAULT 'pending',
                progress    INTEGER NOT NULL DEFAULT 0,
                due_date    TEXT,
                category    TEXT DEFAULT 'general',
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at)")

        # Safely migrate schema for cross-device sync (Phase 4 Task 3)
        cursor.execute("PRAGMA table_info(tasks)")
        task_cols = [r[1] for r in cursor.fetchall()]
        if "deleted_at" not in task_cols:
            cursor.execute("ALTER TABLE tasks ADD COLUMN deleted_at TEXT")
        if "version" not in task_cols:
            cursor.execute("ALTER TABLE tasks ADD COLUMN version INTEGER DEFAULT 1")
        if "origin_device" not in task_cols:
            cursor.execute("ALTER TABLE tasks ADD COLUMN origin_device TEXT DEFAULT 'laptop'")

        conn.commit()
    finally:
        conn.close()


def create_task(
    title: str,
    description: str = "",
    priority: str = "medium",
    status: str = "pending",
    progress: int = 0,
    due_date: Optional[str] = None,
    category: str = "general",
) -> Task:
    """Creates and persists a new task."""
    init_tasks_db()
    import memory
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Task title cannot be empty.")

    prio = priority.lower() if priority and priority.lower() in VALID_PRIORITIES else "medium"
    stat = status.lower() if status and status.lower() in VALID_STATUSES else "pending"
    prog = max(0, min(100, int(progress)))

    now = datetime.now(timezone.utc).isoformat()
    task_id = f"task_{uuid.uuid4().hex[:8]}"

    task = Task(
        id=task_id,
        title=clean_title,
        description=description.strip(),
        priority=prio,
        status=stat,
        progress=prog,
        due_date=due_date,
        category=category,
        created_at=now,
        updated_at=now,
    )

    conn = memory.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO tasks (id, title, description, priority, status, progress, due_date, category, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task.id,
                task.title,
                task.description,
                task.priority,
                task.status,
                task.progress,
                task.due_date,
                task.category,
                task.created_at,
                task.updated_at,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    logger.info(f"[tasks] Created task '{task.id}': {task.title}")
    return task


def list_tasks(status: Optional[str] = None, limit: int = 50) -> List[Task]:
    """Retrieves tasks from SQLite ordered by creation time descending."""
    init_tasks_db()
    import memory
    conn = memory.get_connection()
    try:
        cursor = conn.cursor()

        if status and status.lower() in VALID_STATUSES:
            cursor.execute(
                """
                SELECT id, title, description, priority, status, progress, due_date, category, created_at, updated_at
                FROM tasks
                WHERE status = ? AND (deleted_at IS NULL)
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (status.lower(), limit),
            )
        else:
            cursor.execute(
                """
                SELECT id, title, description, priority, status, progress, due_date, category, created_at, updated_at
                FROM tasks
                WHERE (deleted_at IS NULL)
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            )

        rows = cursor.fetchall()
    finally:
        conn.close()

    tasks = []
    for r in rows:
        tasks.append(
            Task(
                id=r[0],
                title=r[1],
                description=r[2] or "",
                priority=r[3] or "medium",
                status=r[4] or "pending",
                progress=int(r[5] or 0),
                due_date=r[6],
                category=r[7] or "general",
                created_at=r[8],
                updated_at=r[9],
            )
        )
    return tasks


def get_task(task_id: str, include_deleted: bool = False) -> Optional[Task]:
    """Retrieves a single task by ID."""
    init_tasks_db()
    import memory
    conn = memory.get_connection()
    try:
        cursor = conn.cursor()
        if include_deleted:
            cursor.execute(
                """
                SELECT id, title, description, priority, status, progress, due_date, category, created_at, updated_at
                FROM tasks
                WHERE id = ?
                """,
                (task_id,),
            )
        else:
            cursor.execute(
                """
                SELECT id, title, description, priority, status, progress, due_date, category, created_at, updated_at
                FROM tasks
                WHERE id = ? AND (deleted_at IS NULL)
                """,
                (task_id,),
            )
        row = cursor.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return Task(
        id=row[0],
        title=row[1],
        description=row[2] or "",
        priority=row[3] or "medium",
        status=row[4] or "pending",
        progress=int(row[5] or 0),
        due_date=row[6],
        category=row[7] or "general",
        created_at=row[8],
        updated_at=row[9],
    )


def update_task(
    task_id: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    progress: Optional[int] = None,
    due_date: Optional[str] = None,
    category: Optional[str] = None,
) -> Optional[Task]:
    """Updates fields of an existing task."""
    init_tasks_db()
    existing = get_task(task_id)
    if not existing:
        return None

    new_title = title.strip() if title is not None else existing.title
    new_desc = description.strip() if description is not None else existing.description
    new_prio = priority.lower() if (priority and priority.lower() in VALID_PRIORITIES) else existing.priority
    new_status = status.lower() if (status and status.lower() in VALID_STATUSES) else existing.status
    new_prog = max(0, min(100, int(progress))) if progress is not None else existing.progress
    new_due = due_date if due_date is not None else existing.due_date
    new_cat = category.strip() if category is not None else existing.category
    now = datetime.now(timezone.utc).isoformat()

    # If status set to completed and progress wasn't explicitly provided, default to 100%
    if new_status == "completed" and progress is None:
        new_prog = 100
    elif new_prog == 100 and status is None:
        new_status = "completed"

    import memory
    conn = memory.get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE tasks
            SET title = ?, description = ?, priority = ?, status = ?, progress = ?, due_date = ?, category = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_title, new_desc, new_prio, new_status, new_prog, new_due, new_cat, now, task_id),
        )
        conn.commit()
    finally:
        conn.close()

    return get_task(task_id)


def delete_task(task_id: str) -> bool:
    """Soft-deletes a task by ID setting deleted_at tombstone."""
    init_tasks_db()
    import memory
    conn = memory.get_connection()
    try:
        cursor = conn.cursor()
        now = datetime.now(timezone.utc).isoformat()
        cursor.execute("""
            UPDATE tasks
            SET deleted_at = ?, updated_at = ?, version = COALESCE(version, 1) + 1
            WHERE id = ? AND deleted_at IS NULL
        """, (now, now, task_id))
        deleted = cursor.rowcount > 0
        conn.commit()
        return deleted
    finally:
        conn.close()


def parse_task_command(message: str) -> Optional[Dict[str, Any]]:
    """
    Parses conversational task commands:
    - "Add task: buy groceries [priority high]"
    - "Create task analyze dataset"
    - "Mark task task_123 as complete"
    - "Complete task buy groceries"
    - "List my tasks" / "Show tasks"
    """
    clean = message.strip()
    lower = clean.lower()

    # 1. List / show tasks
    if re.search(r"^\s*(?:show|list|get|what are)\s+(?:all\s+|my\s+)?tasks\??\s*$", lower):
        return {"action": "list"}

    # 2. Complete / finish task
    comp_m = re.search(r"^\s*(?:mark|complete|finish)\s+(?:task\s+)?(?:['\"]?)(.+?)(?:['\"]?)\s+(?:as\s+)?(?:done|complete|finished)\s*$", clean, re.IGNORECASE)
    if not comp_m:
        comp_m = re.search(r"^\s*(?:complete|finish)\s+(?:task\s+)?(?:['\"]?)(.+?)(?:['\"]?)\s*$", clean, re.IGNORECASE)
    if comp_m:
        target = comp_m.group(1).strip()
        return {"action": "complete", "target": target}

    # 3. Create / add task
    add_m = re.search(r"^\s*(?:add|create|new)\s+task[:\s]+(.+)$", clean, re.IGNORECASE)
    if not add_m:
        add_m = re.search(r"^\s*todo:?\s+(.+)$", clean, re.IGNORECASE)

    if add_m:
        raw_content = add_m.group(1).strip()
        # Parse optional priority tag: [priority: high] or "priority high"
        priority = "medium"
        prio_m = re.search(r"\b(?:priority\s+|prio\s+|level\s+)(low|medium|high|urgent)\b", raw_content, re.IGNORECASE)
        if prio_m:
            priority = prio_m.group(1).lower()
            raw_content = re.sub(r"\[?\b(?:priority\s+|prio\s+|level\s+)(?:low|medium|high|urgent)\]?", "", raw_content, flags=re.IGNORECASE).strip()

        return {
            "action": "create",
            "title": raw_content,
            "priority": priority,
        }

    return None

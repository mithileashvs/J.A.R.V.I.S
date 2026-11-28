"""
app/api/reminders.py - Reminder Management and Android Companion Sync Endpoints.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

try:
    from app.automation import reminders
except ImportError:
    import reminders

router = APIRouter(tags=["reminders"])


class ReminderPayload(BaseModel):
    id: Optional[str] = None
    client_id: Optional[str] = None
    title: Optional[str] = None
    text: Optional[str] = None
    details: Optional[str] = ""
    due_at: Optional[str] = None
    dueTime: Optional[str] = None
    status: Optional[str] = "PENDING"
    isCompleted: Optional[bool] = False
    recurrence: Optional[str] = "none"
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class ReminderUpdatePayload(BaseModel):
    title: Optional[str] = None
    text: Optional[str] = None
    details: Optional[str] = None
    due_at: Optional[str] = None
    dueTime: Optional[str] = None
    status: Optional[str] = None
    isCompleted: Optional[bool] = None
    recurrence: Optional[str] = None
    updated_at: Optional[str] = None


class RemindersBatchSyncPayload(BaseModel):
    reminders: list[ReminderPayload]


@router.get("/reminders")
@router.get("/api/reminders")
async def api_list_reminders(
    request: Request,
    status: Optional[str] = None,
    limit: int = 100,
):
    rems = reminders.get_reminders(status=status, limit=limit)
    return {"status": "ok", "reminders": rems, "count": len(rems)}


@router.get("/reminders/{reminder_id}")
@router.get("/api/reminders/{reminder_id}")
async def api_get_reminder(reminder_id: str, request: Request):
    rem = reminders.get_reminder(reminder_id)
    if not rem:
        raise HTTPException(status_code=404, detail=f"Reminder with id '{reminder_id}' not found")
    return {"status": "ok", "reminder": rem}


@router.post("/reminders")
@router.post("/api/reminders")
async def api_create_or_update_reminder(payload: ReminderPayload, request: Request):
    text = payload.title or payload.text or "Reminder"
    due_raw = payload.dueTime or payload.due_at
    if due_raw:
        try:
            due_dt = datetime.fromisoformat(due_raw)
        except Exception:
            due_dt = datetime.now(timezone.utc)
    else:
        due_dt = datetime.now(timezone.utc)

    rem = reminders.create_reminder(
        session_id="api",
        text=text,
        due_at=due_dt,
        client_id=payload.id or payload.client_id,
        details=payload.details,
        recurrence=payload.recurrence,
    )
    return {"status": "ok", "reminder": rem}


@router.put("/reminders/{reminder_id}")
@router.put("/api/reminders/{reminder_id}")
async def api_update_reminder(reminder_id: str, payload: ReminderUpdatePayload, request: Request):
    existing = reminders.get_reminder(reminder_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"Reminder with id '{reminder_id}' not found")

    text = payload.title or payload.text or existing["text"]
    due_at = payload.dueTime or payload.due_at or existing["due_at"]
    status = payload.status or (reminders.STATUS_DELIVERED if payload.isCompleted else existing["status"])
    details = payload.details if payload.details is not None else existing.get("details", "")
    recurrence = payload.recurrence if payload.recurrence is not None else existing.get("recurrence", "none")

    updated = reminders.upsert_reminders_batch([{
        "id": existing["id"],
        "client_id": existing["client_id"],
        "title": text,
        "text": text,
        "dueTime": due_at,
        "due_at": due_at,
        "status": status,
        "isCompleted": (status == reminders.STATUS_DELIVERED),
        "details": details,
        "recurrence": recurrence,
        "updated_at": payload.updated_at or datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }], session_id="api")

    res = updated[0] if updated else existing
    return {"status": "ok", "reminder": res}


@router.delete("/reminders/{reminder_id}")
@router.delete("/api/reminders/{reminder_id}")
async def api_delete_reminder(reminder_id: str, request: Request):
    deleted = reminders.delete_reminder(reminder_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Reminder with id '{reminder_id}' not found")
    return {"status": "ok", "deleted": True, "reminder_id": reminder_id}


@router.post("/reminders/sync")
@router.post("/api/reminders/sync")
async def api_sync_reminders_batch(payload: RemindersBatchSyncPayload, request: Request):
    items = [item.dict() for item in payload.reminders]
    synced = reminders.upsert_reminders_batch(items, session_id="companion-sync")
    return {"status": "ok", "synced": len(synced), "reminders": synced}


class SnoozePayload(BaseModel):
    minutes: Optional[int] = 10


class TimerCreatePayload(BaseModel):
    duration_seconds: int
    label: Optional[str] = "Timer"
    origin_device: Optional[str] = "laptop"


@router.post("/api/reminders/{reminder_id}/snooze")
@router.post("/reminders/{reminder_id}/snooze")
async def api_snooze_reminder(reminder_id: str, payload: Optional[SnoozePayload] = None):
    mins = payload.minutes if payload and payload.minutes else 10
    updated = reminders.snooze(reminder_id, minutes=mins)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Reminder with id '{reminder_id}' not found")
    return {"status": "ok", "reminder": updated, "snoozed_minutes": mins}


@router.post("/api/reminders/{reminder_id}/dismiss")
@router.post("/reminders/{reminder_id}/dismiss")
async def api_dismiss_reminder(reminder_id: str):
    updated = reminders.dismiss(reminder_id)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Reminder with id '{reminder_id}' not found")
    return {"status": "ok", "reminder": updated, "dismissed": True}


@router.post("/api/reminders/{reminder_id}/complete")
@router.post("/reminders/{reminder_id}/complete")
async def api_complete_reminder(reminder_id: str):
    updated = reminders.complete(reminder_id)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Reminder with id '{reminder_id}' not found")
    return {"status": "ok", "reminder": updated, "completed": True}


@router.get("/api/timers")
@router.get("/timers")
async def api_list_timers(status: Optional[str] = "PENDING"):
    timers = reminders.get_reminders(status=status, kind="timer")
    return {"status": "ok", "timers": timers, "count": len(timers)}


@router.post("/api/timers")
@router.post("/timers")
async def api_create_timer(payload: TimerCreatePayload):
    timer = reminders.create_timer(
        duration_seconds=payload.duration_seconds,
        label=payload.label or "Timer",
        origin_device=payload.origin_device or "laptop",
    )
    return {"status": "ok", "timer": timer}


@router.delete("/api/timers/{timer_id}")
@router.delete("/timers/{timer_id}")
async def api_cancel_timer(timer_id: str):
    cancelled = reminders.cancel_timer(timer_id)
    if not cancelled:
        raise HTTPException(status_code=404, detail=f"Timer with id '{timer_id}' not found or already stopped")
    return {"status": "ok", "cancelled": True, "timer_id": timer_id}

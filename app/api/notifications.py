"""
app/api/notifications.py - Notification Management Endpoints.
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

try:
    from app.projects import notifications
except ImportError:
    import notifications

from app.ws.manager import manager

router = APIRouter(tags=["notifications"])


class NotificationCreatePayload(BaseModel):
    title: str
    message: str
    type: Optional[str] = "info"
    source: Optional[str] = "user"


@router.get("/notifications")
@router.get("/api/notifications")
async def list_notifications_endpoint(unread_only: bool = False, limit: int = 50):
    return {"status": "ok", "notifications": [n.to_dict() for n in notifications.list_notifications(unread_only=unread_only, limit=limit)]}


@router.post("/notifications")
@router.post("/api/notifications")
async def create_notification_endpoint(payload: NotificationCreatePayload):
    n = notifications.create_notification(
        title=payload.title,
        message=payload.message,
        notif_type=payload.type or "info",
        source=payload.source or "user",
    )
    await manager.broadcast({"type": "notification", "data": n.to_dict()})
    return {"status": "ok", "notification": n.to_dict()}


@router.post("/notifications/{notif_id}/read")
@router.post("/api/notifications/{notif_id}/read")
async def mark_notification_read_endpoint(notif_id: str):
    ok = notifications.mark_as_read(notif_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Notification '{notif_id}' not found")
    return {"status": "ok", "id": notif_id, "is_read": 1}


@router.post("/notifications/clear")
@router.post("/api/notifications/clear")
async def clear_notifications_endpoint():
    count = notifications.clear_all_notifications()
    await manager.broadcast({"type": "notifications_cleared"})
    return {"status": "ok", "cleared_count": count}


@router.delete("/notifications/{notif_id}")
@router.delete("/api/notifications/{notif_id}")
async def delete_notification_endpoint(notif_id: str):
    ok = notifications.delete_notification(notif_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Notification '{notif_id}' not found")
    return {"status": "ok", "deleted": True, "id": notif_id}

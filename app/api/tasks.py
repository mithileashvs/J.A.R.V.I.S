"""
app/api/tasks.py - Task Management Endpoints.
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

try:
    from app.projects import tasks, notifications
except ImportError:
    import tasks
    import notifications

from app.ws.manager import manager

router = APIRouter(tags=["tasks"])


class TaskCreatePayload(BaseModel):
    title: str
    description: Optional[str] = ""
    priority: Optional[str] = "medium"
    status: Optional[str] = "pending"
    progress: Optional[int] = 0
    due_date: Optional[str] = None
    category: Optional[str] = "general"


class TaskUpdatePayload(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    progress: Optional[int] = None
    due_date: Optional[str] = None
    category: Optional[str] = None


@router.get("/tasks")
@router.get("/api/tasks")
async def list_tasks_endpoint(status: Optional[str] = None, limit: int = 50):
    return {"status": "ok", "tasks": [t.to_dict() for t in tasks.list_tasks(status=status, limit=limit)]}


@router.get("/tasks/{task_id}")
@router.get("/api/tasks/{task_id}")
async def get_task_endpoint(task_id: str):
    t = tasks.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
    return {"status": "ok", "task": t.to_dict()}


@router.post("/tasks")
@router.post("/api/tasks")
async def create_task_endpoint(payload: TaskCreatePayload):
    t = tasks.create_task(
        title=payload.title,
        description=payload.description or "",
        priority=payload.priority or "medium",
        status=payload.status or "pending",
        progress=payload.progress or 0,
        due_date=payload.due_date,
        category=payload.category or "general",
    )
    notif = notifications.create_notification(
        title="Task Created",
        message=f"Created task: {t.title}",
        notif_type="info",
        source="system",
    )
    await manager.broadcast({"type": "task_created", "task": t.to_dict()})
    await manager.broadcast({"type": "notification", "data": notif.to_dict()})
    return {"status": "ok", "task": t.to_dict()}


@router.put("/tasks/{task_id}")
@router.patch("/tasks/{task_id}")
@router.put("/api/tasks/{task_id}")
@router.patch("/api/tasks/{task_id}")
async def update_task_endpoint(task_id: str, payload: TaskUpdatePayload):
    updated = tasks.update_task(
        task_id=task_id,
        title=payload.title,
        description=payload.description,
        priority=payload.priority,
        status=payload.status,
        progress=payload.progress,
        due_date=payload.due_date,
        category=payload.category,
    )
    if not updated:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")

    if updated.status == "completed":
        notif = notifications.create_notification(
            title="Task Completed",
            message=f"Task completed: {updated.title}",
            notif_type="success",
            source="system",
        )
        await manager.broadcast({"type": "notification", "data": notif.to_dict()})

    await manager.broadcast({"type": "task_updated", "task": updated.to_dict()})
    return {"status": "ok", "task": updated.to_dict()}


@router.delete("/tasks/{task_id}")
@router.delete("/api/tasks/{task_id}")
async def delete_task_endpoint(task_id: str):
    deleted = tasks.delete_task(task_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
    await manager.broadcast({"type": "task_deleted", "task_id": task_id})
    return {"status": "ok", "deleted": True, "task_id": task_id}

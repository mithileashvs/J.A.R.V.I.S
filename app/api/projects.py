"""
app/api/projects.py - Projects and Daily Briefing Endpoints.
"""

import asyncio
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Request

try:
    from app.projects import project_memory, system_health
except ImportError:
    import project_memory
    import system_health

try:
    from app.automation import reminders
except ImportError:
    import reminders

router = APIRouter(tags=["projects"])


@router.get("/api/projects")
async def api_list_projects(request: Request):
    """List indexed projects from project memory."""
    projects = await asyncio.to_thread(project_memory.list_projects)
    return {"status": "ok", "projects": projects}


@router.get("/api/projects/facts")
async def api_get_project_facts(project_path: str, request: Request, kind: Optional[str] = None):
    """Get facts recorded for a project."""
    facts = await asyncio.to_thread(project_memory.get_facts, project_path, kind=kind)
    return {"status": "ok", "project_path": project_path, "facts": facts}


@router.get("/api/briefing")
async def api_daily_briefing(request: Request):
    """Aggregate real workstation & personal assistant daily briefing."""
    pending_reminders = await asyncio.to_thread(reminders.get_reminders, reminders.STATUS_PENDING, limit=10)
    metrics = await asyncio.to_thread(system_health.get_system_metrics)
    projects = await asyncio.to_thread(project_memory.list_projects)
    now_dt = datetime.now()
    hour = now_dt.hour
    if hour < 12:
        greeting = "Good morning."
    elif hour < 18:
        greeting = "Good afternoon."
    else:
        greeting = "Good evening."

    return {
        "status": "ok",
        "greeting": greeting,
        "date_formatted": now_dt.strftime("%A, %B %d, %Y"),
        "reminders_count": len(pending_reminders),
        "reminders": pending_reminders,
        "workstation_summary": {
            "cpu_percent": metrics.get("cpu_percent"),
            "ram_percent": metrics.get("ram_percent"),
            "disk_percent": metrics.get("disk_percent"),
            "online": True,
        },
        "projects_count": len(projects),
    }

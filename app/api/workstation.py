"""
app/api/workstation.py - Windows Workstation Telemetry and Security Endpoints.
"""

import asyncio
from fastapi import APIRouter, Request
from pydantic import BaseModel

try:
    from app.projects import system_health
except ImportError:
    import system_health

router = APIRouter(tags=["workstation"])


class CleanPreviewRequest(BaseModel):
    category_keys: list[str] = ["temp", "prefetch", "crash_dumps"]


@router.get("/api/workstation/metrics")
async def api_workstation_metrics(request: Request):
    """Real Windows workstation metrics for CPU, RAM, Disk, and uptime."""
    metrics = await asyncio.to_thread(system_health.get_system_metrics)
    return {"status": "ok", "metrics": metrics}


@router.get("/api/workstation/security")
async def api_workstation_security(request: Request):
    """Windows Defender security and threat telemetry."""
    status = await asyncio.to_thread(system_health.get_security_status)
    threats = await asyncio.to_thread(system_health.get_threat_detections)
    scan_state = await asyncio.to_thread(system_health.get_scan_state, status)
    return {
        "status": "ok",
        "security_status": status,
        "threats": threats,
        "scan_state": scan_state,
    }


@router.post("/api/workstation/security/scan")
async def api_workstation_security_scan(request: Request):
    """Start Windows Defender quick security scan."""
    result = await asyncio.to_thread(system_health.start_scan, "quick")
    return {"status": "ok", "scan": result}


@router.get("/api/workstation/storage_summary")
async def api_workstation_storage_summary(request: Request):
    """Windows workstation safe junk storage analysis."""
    analysis = await asyncio.to_thread(system_health.analyze_storage)
    return {"status": "ok", "analysis": analysis}


@router.post("/api/workstation/clean_preview")
async def api_workstation_clean_preview(payload: CleanPreviewRequest, request: Request):
    """Preview reclaimable space with dry_run=True."""
    preview = await asyncio.to_thread(system_health.clean_junk, payload.category_keys, dry_run=True)
    return {"status": "ok", "preview": preview}

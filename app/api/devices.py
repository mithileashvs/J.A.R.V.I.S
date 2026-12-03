"""
app/api/devices.py - Companion Device Pairing, Revocation, Session Grants & Workflow Inspection API.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core import device_trust
from app.core.network_security import (
    _extract_client_network_info,
    authorize_session_request,
    resolve_request_principal,
)
from app.ws.manager import manager

logger = logging.getLogger("jarvis.api.devices")

router = APIRouter(tags=["devices"])


class PairChallengeRequest(BaseModel):
    device_label: Optional[str] = Field(default="Android Companion", max_length=100)
    ttl_seconds: int = Field(default=300, ge=30, le=900)
    scopes: Optional[List[str]] = None
    authorize_desktop_sessions: bool = False


class PairCompleteRequest(BaseModel):
    pairing_code: str = Field(..., min_length=4, max_length=128)
    device_id: Optional[str] = Field(default=None, max_length=64)
    device_name: Optional[str] = Field(default="Android Companion", max_length=80)
    platform: str = Field(default="android", max_length=24)
    challenge_id: Optional[str] = Field(default=None, max_length=64)


class RevokeDeviceRequest(BaseModel):
    reason: str = Field(default="revoked_by_owner", max_length=120)


def _summarize_workflow(wf: Any) -> Dict[str, Any]:
    steps_out = []
    any_failed = False
    all_verified = bool(wf.steps)
    for idx, step in enumerate(wf.steps or [], start=1):
        s_dict = step.to_dict() if hasattr(step, "to_dict") else {}
        outcome_val = str(s_dict.get("outcome") or "").lower()
        step_status_val = str(s_dict.get("status") or "").lower()
        if outcome_val == "verified_success":
            ver_status = "VERIFIED_SUCCESS"
        elif outcome_val in ("verified_failure", "failed") or step_status_val == "failed":
            ver_status = "VERIFIED_FAILURE"
            any_failed = True
            all_verified = False
        elif step_status_val in ("done", "completed"):
            ver_status = "VERIFIED_SUCCESS"
        else:
            ver_status = "UNVERIFIED"
            all_verified = False
        s_dict["step_index"] = idx
        s_dict["verification_status"] = ver_status
        steps_out.append(s_dict)

    wf_status_val = wf.status.value if hasattr(wf.status, "value") else str(wf.status)
    wf_status_lower = wf_status_val.lower()
    if any_failed or wf_status_lower == "failed":
        overall_ver = "FAILED"
    elif wf_status_lower == "completed" and all_verified:
        overall_ver = "VERIFIED"
    elif any(s.get("verification_status") == "VERIFIED_SUCCESS" for s in steps_out):
        overall_ver = "PARTIAL"
    else:
        overall_ver = "UNVERIFIED"

    return {
        "workflow_id": wf.id,
        "kind": wf.kind,
        "goal": wf.goal,
        "status": wf_status_val,
        "session_id": wf.session_id,
        "principal_id": getattr(wf, "principal_id", ""),
        "current_step": wf.current_step,
        "total_steps": len(steps_out),
        "max_steps": wf.max_steps,
        "tool_calls_made": wf.tool_calls_made,
        "approvals_remaining": getattr(wf, "approvals_remaining", 0),
        "stopped_reason": wf.stopped_reason,
        "verification_status": overall_ver,
        "constraints": list(getattr(wf, "constraints", []) or []),
        "steps": steps_out,
        "errors": list(wf.errors or []),
        "pending_input": getattr(wf, "pending_input", None),
        "created_at": wf.created_at.isoformat() if hasattr(wf.created_at, "isoformat") else str(wf.created_at),
    }


@router.post("/api/devices/pair/challenge")
@router.post("/devices/pair/challenge")
async def create_device_pairing_challenge(payload: PairChallengeRequest, request: Request):
    """Issue a single-use pairing code authorized strictly by the local desktop operator."""
    info = resolve_request_principal(request)
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if not info["is_loopback"] or info["principal_id"] != "desktop:loopback":
        raise HTTPException(
            status_code=403,
            detail="Pairing challenges may only be created by the local desktop operator.",
        )

    scopes = list(payload.scopes) if payload.scopes is not None else list(device_trust.DEFAULT_COMPANION_SCOPES)
    if payload.authorize_desktop_sessions:
        for s in ("sessions:desktop", "tools:confirm:desktop"):
            if s not in scopes:
                scopes.append(s)

    challenge = device_trust.create_pairing_challenge(
        created_by_principal=info["principal_id"],
        device_label=payload.device_label or "Android Companion",
        scopes=scopes,
        ttl_seconds=payload.ttl_seconds,
    )
    return {"status": "ok", **challenge}


@router.post("/api/devices/pair/complete")
@router.post("/devices/pair/complete")
async def complete_device_pairing(payload: PairCompleteRequest, request: Request):
    """Exchange a valid single-use desktop pairing code for a per-device credential."""
    client_host, _, _ = _extract_client_network_info(request)
    result = device_trust.complete_pairing(
        pairing_code=payload.pairing_code,
        device_id=payload.device_id,
        device_name=payload.device_name or "Android Companion",
        platform=payload.platform or "android",
        client_ip=client_host or "unknown",
        challenge_id=payload.challenge_id,
    )
    if not result.get("ok"):
        return JSONResponse(
            status_code=int(result.get("http_status", 401)),
            content={
                "status": "error",
                "error": result.get("error_code", "pairing_failed"),
                "detail": result.get("detail", "Pairing failed."),
            },
        )
    return {
        "status": "ok",
        "server_id": "jarvis-backend",
        "device_id": result["device_id"],
        "principal_id": result["principal_id"],
        "device_token": result["device_token"],
        "device_name": result["device_name"],
        "platform": result["platform"],
        "scopes": result["scopes"],
        "paired_at": result["paired_at"],
    }


@router.get("/api/devices")
@router.get("/devices")
async def list_paired_devices(request: Request, include_revoked: bool = True):
    """List paired companion devices (desktop sees all; companion sees only itself)."""
    info = resolve_request_principal(request)
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")

    principal_id = info["principal_id"]
    if principal_id == "desktop:loopback":
        return {"status": "ok", "devices": device_trust.list_devices(include_revoked=include_revoked)}

    own_dev_id = device_trust.extract_device_id_from_principal(principal_id)
    dev = device_trust.get_device(own_dev_id) if own_dev_id else None
    devices = [dev.to_public_dict()] if (dev and (include_revoked or not dev.is_revoked)) else []
    return {"status": "ok", "devices": devices}


@router.post("/api/devices/{device_id}/revoke")
@router.post("/devices/{device_id}/revoke")
async def revoke_paired_device(
    device_id: str,
    request: Request,
    payload: Optional[RevokeDeviceRequest] = None,
):
    """Immediately revoke a companion device and terminate its active WebSocket sessions."""
    info = resolve_request_principal(request)
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")

    caller_principal = info["principal_id"]
    target_principal = f"device:companion:{device_id}"
    if caller_principal != "desktop:loopback" and caller_principal != target_principal:
        raise HTTPException(
            status_code=403,
            detail="Not authorized to revoke another device.",
        )

    reason = payload.reason if payload else "revoked_by_owner"
    revoked = device_trust.revoke_device(device_id, reason=reason, revoked_by=caller_principal)
    if revoked is None:
        raise HTTPException(status_code=404, detail=f"Device '{device_id}' not found.")

    from app.tools.permissions import permission_manager
    invalidated_confs = permission_manager.revoke_pending_for_principal(target_principal)
    closed_ws = await manager.disconnect_principal(target_principal, reason="Device credential revoked")
    return {
        "status": "revoked",
        "device": revoked.to_public_dict(),
        "disconnected_sockets": closed_ws,
        "invalidated_confirmations": invalidated_confs,
    }


@router.post("/api/devices/{device_id}/sessions/{session_id}/grant")
@router.post("/devices/{device_id}/sessions/{session_id}/grant")
async def grant_companion_session_access(device_id: str, session_id: str, request: Request):
    """Explicitly authorize an enrolled companion device to access a specific desktop session."""
    info = resolve_request_principal(request)
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if not info["is_loopback"] or info["principal_id"] != "desktop:loopback":
        raise HTTPException(status_code=403, detail="Only local desktop operator may grant session access.")

    dev = device_trust.get_device(device_id)
    if dev is None or dev.is_revoked:
        raise HTTPException(status_code=404, detail=f"Active companion device '{device_id}' not found.")

    device_trust.grant_session_access(session_id, dev.principal_id, granted_by=info["principal_id"])
    manager.authorize_companion(session_id, dev.principal_id)
    return {
        "status": "granted",
        "device_id": device_id,
        "principal_id": dev.principal_id,
        "session_id": session_id,
    }


def _authorize_workflow_access(request: Request, wf: Any, *, required_scope: str = "workflows") -> str:
    info = resolve_request_principal(request)
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    caller_principal = info["principal_id"]
    wf_owner = getattr(wf, "principal_id", "") or None
    if not wf_owner and getattr(wf, "session_id", None):
        sess_owner = device_trust.get_session_owner(wf.session_id)
        wf_owner = sess_owner[0] if sess_owner else "desktop:loopback"

    allowed, reason = device_trust.check_principal_device_policy(
        caller_principal,
        target_owner=wf_owner or "desktop:loopback",
        session_id=getattr(wf, "session_id", None),
        required_scope=required_scope,
    )
    if not allowed:
        raise HTTPException(status_code=403, detail=f"Workflow access denied ({reason}).")
    return caller_principal


@router.get("/api/workflows")
@router.get("/workflows")
async def list_workflows_endpoint(
    request: Request,
    session_id: Optional[str] = None,
    status: Optional[str] = None,
):
    """List workflows visible to the caller principal/session with Phase 5 verification status."""
    from app.automation.workflow_engine import workflow_engine

    info = resolve_request_principal(request)
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")

    if session_id:
        allowed, _, reason = authorize_session_request(request, session_id, required_scope="workflows")
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Unauthorized workflow session query ({reason}).")

    caller_principal = info["principal_id"]
    results = []
    for wf in workflow_engine.list_workflows():
        if session_id and wf.session_id != session_id:
            continue
        wf_status_val = wf.status.value if hasattr(wf.status, "value") else str(wf.status)
        if status and wf_status_val.lower() != status.strip().lower():
            continue
        wf_owner = getattr(wf, "principal_id", "") or None
        if not wf_owner and wf.session_id:
            sess_owner = device_trust.get_session_owner(wf.session_id)
            wf_owner = sess_owner[0] if sess_owner else "desktop:loopback"
        allowed, _ = device_trust.check_principal_device_policy(
            caller_principal,
            target_owner=wf_owner or "desktop:loopback",
            session_id=wf.session_id,
            required_scope="workflows",
        )
        if allowed:
            results.append(_summarize_workflow(wf))

    return {"status": "ok", "workflows": results, "count": len(results)}


@router.get("/api/workflows/{workflow_id}")
@router.get("/workflows/{workflow_id}")
async def get_workflow_endpoint(workflow_id: str, request: Request):
    """Get structured workflow execution and verification status by ID."""
    from app.automation.workflow_engine import workflow_engine

    wf = workflow_engine.get(workflow_id, include_terminal=True)
    if wf is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found.")

    _authorize_workflow_access(request, wf)
    return {"status": "ok", "workflow": _summarize_workflow(wf)}


@router.post("/api/workflows/{workflow_id}/cancel")
@router.post("/workflows/{workflow_id}/cancel")
async def cancel_workflow_endpoint(workflow_id: str, request: Request):
    """Cancel an active or paused workflow cleanly if authorized."""
    from app.automation.workflow_engine import workflow_engine

    wf = workflow_engine.get(workflow_id, include_terminal=True)
    if wf is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found.")

    _authorize_workflow_access(request, wf)
    cancelled = workflow_engine.cancel(workflow_id)
    summary = _summarize_workflow(wf)
    if cancelled and wf.session_id:
        await manager.broadcast(
            {"type": "workflow_update", "workflow": summary, "session_id": wf.session_id},
            session_id=wf.session_id,
        )
    return {"status": "ok" if cancelled else "already_terminal", "cancelled": cancelled, "workflow": summary}

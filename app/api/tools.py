"""
app/api/tools.py - Tool Registry, Execution, Confirmations, and Audit Endpoints.
"""

from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

try:
    from app.tools.tool_registry import tool_registry
    from app.tools.permissions import permission_manager, PermissionLevel
    from app.tools.action_lifecycle import action_lifecycle, ActionState
except ImportError:
    from tool_registry import tool_registry
    from permissions import permission_manager, PermissionLevel
    from action_lifecycle import action_lifecycle, ActionState

try:
    from app.automation.workflow_engine import workflow_engine, is_active as _workflow_is_active
except ImportError:
    from workflow_engine import workflow_engine, is_active as _workflow_is_active

try:
    from app.core.state import state_manager, JarvisState
except ImportError:
    from state import state_manager, JarvisState

try:
    from app.memory import log_event
except ImportError:
    from memory import log_event

from app.ws.manager import manager
from app.core.network_security import _is_loopback_connection

router = APIRouter(tags=["tools"])


class RunToolRequest(BaseModel):
    tool: str = Field(..., max_length=128)
    args: dict = Field(default_factory=dict)
    operation_id: Optional[str] = Field(default=None, max_length=128)


class ResolveConfirmationRequest(BaseModel):
    approved: bool
    session_id: Optional[str] = None
    tool: Optional[str] = None
    args: Optional[dict] = None


@router.get("/tools")
async def list_tools():
    """
    List every registered tool with its permission level and whether
    it's actually implemented yet — see tool_registry.py.
    """
    return {
        "tools": [
            {
                "name": spec.name,
                "description": spec.description,
                "permission": spec.permission.value,
                "implemented": spec.implemented,
            }
            for spec in tool_registry.list_tools()
        ]
    }


@router.post("/tools/cancel_pending")
async def cancel_pending_tools():
    """Cancel and clear any pending confirmations immediately (Emergency Stop)."""
    # Cancel pending action records in action_lifecycle
    for cid in list(permission_manager._pending.keys()):
        act_rec = action_lifecycle.get_by_confirmation_id(cid)
        if act_rec and act_rec.state == ActionState.AWAITING_CONFIRMATION:
            action_lifecycle.transition(
                act_rec.action_id,
                ActionState.CANCELLED,
                detail="Emergency stop / cancellation",
            )
    cancelled = permission_manager.clear_all_pending()
    log_event("tools_cancelled", f"Cleared {cancelled} pending confirmations")
    # Cancel any active running workflows
    for wf in list(workflow_engine._workflows.values()):
        if wf and _workflow_is_active(wf.status):
            workflow_engine.cancel(wf.id)
    # Immediately broadcast IDLE to stop all executing animations
    await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)
    await manager.broadcast({
        "type": "cancellation",
        "status": "cancelled",
        "detail": "Emergency stop cleared all pending operations.",
    })
    return {"status": "ok", "cancelled": cancelled}


@router.post("/tools/run")
async def run_tool_endpoint(request: RunToolRequest):
    """
    Run a tool through the permission-aware registry. SAFE tools run
    immediately; CONFIRM tools return pending_confirmation and must be
    resolved via /confirmations/{id} before they actually execute;
    BLOCKED tools never run.
    """
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast)
    try:
        result = await tool_registry.run_tool(
            request.tool,
            request.args,
            broadcast=manager.broadcast,
            operation_id=request.operation_id,
        )
        log_event("tool_run", f"{request.tool} -> {result.get('status')}")
        return result
    finally:
        await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)


@router.get("/confirmations/pending")
async def list_pending_confirmations(request: Request = None, session_id: Optional[str] = None):
    """List all currently pending, unresolved confirmations scoped to session and principal."""
    eff_session = session_id or (request.headers.get("X-Session-ID") if request else None) or (request.query_params.get("session_id") if request else None)
    device_id = (request.headers.get("X-Jarvis-Device-ID") if request else None) or (request.headers.get("X-Client-ID") if request else None)
    client_host = getattr(request.client, "host", "") if request and request.client else ""
    is_loopback = _is_loopback_connection(client_host, request.headers.get("x-forwarded-for", "") if request else "")
    principal_id = "desktop:loopback" if is_loopback else (f"device:companion:{device_id}" if device_id else "device:companion")

    pending = permission_manager.list_pending(session_id=eff_session, principal_id=principal_id)
    return {
        "pending": [
            {
                "id": c.id,
                "tool": c.tool_name,
                "args": c.args,
                "reason": c.reason,
                "session_id": c.session_id,
                "created_at": c.created_at.isoformat(),
            }
            for c in pending
        ]
    }


@router.post("/confirmations/{confirmation_id}")
async def resolve_confirmation_endpoint(
    confirmation_id: str,
    request: ResolveConfirmationRequest,
    http_req: Request = None,
):
    """
    User's Allow/Deny response to a pending tool confirmation.
    Enforces ownership validation, expiry, single-use, and permission re-checks.
    """
    eff_session = request.session_id or (http_req.headers.get("X-Session-ID") if http_req else None) or (http_req.query_params.get("session_id") if http_req else None)
    device_id = (http_req.headers.get("X-Jarvis-Device-ID") if http_req else None) or (http_req.headers.get("X-Client-ID") if http_req else None)
    client_host = getattr(http_req.client, "host", "") if http_req and http_req.client else ""
    is_loopback = _is_loopback_connection(client_host, http_req.headers.get("x-forwarded-for", "") if http_req else "")
    principal_id = "desktop:loopback" if is_loopback else (f"device:companion:{device_id}" if device_id else "device:companion")

    confirmation = permission_manager.resolve_confirmation(
        confirmation_id,
        request.approved,
        expected_tool=request.tool,
        expected_args=request.args,
        session_id=eff_session,
        principal_id=principal_id,
    )
    if confirmation is None:
        raise HTTPException(
            status_code=404,
            detail="Unknown, expired, already resolved, or unauthorized confirmation id",
        )

    # Recheck action permissions immediately before execution:
    spec = tool_registry.get(confirmation.tool_name)
    if spec and hasattr(spec, "permission") and getattr(spec.permission, "value", spec.permission) == "BLOCKED":
        raise HTTPException(
            status_code=403,
            detail=f"Tool '{confirmation.tool_name}' is BLOCKED and cannot be executed.",
        )

    action_rec = action_lifecycle.get_by_confirmation_id(confirmation_id)

    log_event(
        "confirmation_resolved",
        f"{confirmation.tool_name} ({confirmation_id}) -> "
        f"{'approved' if request.approved else 'denied'}"
    )

    result = {"id": confirmation_id, "tool": confirmation.tool_name, "approved": request.approved}

    if request.approved:
        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast)
        try:
            run_result = await tool_registry.run_tool(
                confirmation.tool_name,
                confirmation.args,
                broadcast=manager.broadcast,
                auto_approved=True,
                action_id=action_rec.action_id if action_rec else None,
                operation_id=action_rec.operation_id if action_rec else None,
            )
            result["execution"] = run_result
        finally:
            await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)
    else:
        if action_rec:
            action_lifecycle.transition(
                action_rec.action_id,
                ActionState.CANCELLED,
                detail="User denied confirmation",
            )

    return result


@router.get("/tools/audit")
async def get_tools_audit(limit: int = 50, tool: Optional[str] = None):
    """Retrieve the recent tool action audit log with sensitive parameters redacted."""
    return {"audit_log": action_lifecycle.get_audit_trail(limit=limit, tool_name=tool)}


@router.get("/tools/actions/{action_id}")
async def get_tool_action(action_id: str):
    """Retrieve full lifecycle history of a specific tool execution action."""
    rec = action_lifecycle.get_action(action_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found")
    return rec.to_dict()

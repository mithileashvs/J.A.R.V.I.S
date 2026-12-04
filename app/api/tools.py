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
from app.core.network_security import authorize_session_request, resolve_request_principal

router = APIRouter(tags=["tools"])


class RunToolRequest(BaseModel):
    tool: str = Field(..., max_length=128)
    args: dict = Field(default_factory=dict)
    operation_id: Optional[str] = Field(default=None, max_length=128)
    session_id: Optional[str] = Field(default=None, max_length=128)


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
async def cancel_pending_tools(request: Request = None):
    """Cancel and clear any pending confirmations immediately (Emergency Stop)."""
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")

    principal_id = info["principal_id"]
    if principal_id != "desktop:loopback":
        raise HTTPException(status_code=403, detail="Global emergency stop is restricted to desktop operator.")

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
async def run_tool_endpoint(request: RunToolRequest, http_req: Request = None):
    """
    Run a tool through the permission-aware registry. SAFE tools run
    immediately; CONFIRM tools return pending_confirmation and must be
    resolved via /confirmations/{id} before they actually execute;
    BLOCKED tools never run.
    """
    info = resolve_request_principal(http_req) if http_req else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    principal_id = info["principal_id"] or "desktop:loopback"
    if getattr(request, "session_id", None):
        allowed, _, reason = authorize_session_request(http_req, request.session_id, register_if_new=True)
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Session access denied ({reason}).")

    from app.core import device_trust
    tool_scope = None
    tool_hash = None
    if request.operation_id:
        tool_scope = device_trust.build_idempotency_scope_key(
            "tools:run",
            device_id=info.get("device_id") or device_trust.extract_device_id_from_principal(principal_id),
            session_id=request.session_id,
        )
        tool_hash = device_trust.compute_idempotency_payload_hash(
            "tools:run",
            {"tool": request.tool, "args": request.args},
            session_id=request.session_id or "",
        )
        idem_state, cached = device_trust.begin_idempotent_request(
            principal_id,
            tool_scope,
            request.operation_id,
            payload_hash=tool_hash,
            device_id=info.get("device_id"),
            session_id=request.session_id,
            logical_operation="tools:run",
            is_mutating=True,
        )
        if idem_state == "completed" and cached is not None:
            return {**cached, "idempotent_replay": True}
        if idem_state == "in_flight":
            raise HTTPException(status_code=409, detail="Duplicate operation_id is currently executing.")
        if idem_state == "payload_conflict":
            raise HTTPException(status_code=409, detail="operation_id cannot be reused with modified tool or arguments.")
        if idem_state in ("indeterminate", "cancelled"):
            raise HTTPException(
                status_code=409,
                detail=f"Prior operation state is '{idem_state}'; issue a new operation_id after verification.",
            )

    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast)
    try:
        result = await tool_registry.run_tool(
            request.tool,
            request.args,
            broadcast=manager.broadcast,
            operation_id=request.operation_id,
            session_id=request.session_id,
            principal_id=principal_id,
        )
        log_event("tool_run", f"{request.tool} -> {result.get('status')}")
        if request.operation_id and tool_scope:
            device_trust.complete_idempotent_request(principal_id, tool_scope, request.operation_id, result)
        return result
    except Exception as exc:
        if request.operation_id and tool_scope:
            device_trust.abort_idempotent_request(
                principal_id,
                tool_scope,
                request.operation_id,
                outcome="indeterminate",
                pre_execution=False,
                detail=str(exc)[:120],
            )
        raise
    finally:
        await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)


@router.get("/confirmations/pending")
async def list_pending_confirmations(request: Request = None, session_id: Optional[str] = None):
    """List all currently pending, unresolved confirmations scoped to session and principal."""
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    eff_session = session_id or (request.headers.get("X-Session-ID") if request else None) or (request.query_params.get("session_id") if request else None)
    principal_id = info["principal_id"] or "device:companion"

    if eff_session and request is not None:
        allowed, _, reason = authorize_session_request(request, eff_session, required_scope="tools:confirm")
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Unauthorized confirmation listing ({reason}).")

    pending = permission_manager.list_pending(session_id=eff_session, principal_id=principal_id)
    return {
        "pending": [
            {
                "id": c.id,
                "tool": c.tool_name,
                "args": c.args,
                "reason": c.reason,
                "session_id": c.session_id,
                "fingerprint": c.fingerprint,
                "created_at": c.created_at.isoformat(),
                "expires_at": c.expires_at.isoformat() if c.expires_at else None,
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
    Enforces ownership validation, device revocation, expiry, single-use, and permission re-checks.
    """
    info = resolve_request_principal(http_req) if http_req else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required or device revoked.")

    eff_session = request.session_id or (http_req.headers.get("X-Session-ID") if http_req else None) or (http_req.query_params.get("session_id") if http_req else None)
    principal_id = info["principal_id"] or "device:companion"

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
        # Final revocation recheck immediately before authorized execution (JAR-057)
        from app.core import device_trust
        for cand_p in (principal_id, confirmation.principal_id):
            d_id = device_trust.extract_device_id_from_principal(cand_p)
            if d_id and device_trust.is_device_revoked(d_id):
                if action_rec:
                    action_lifecycle.transition(
                        action_rec.action_id,
                        ActionState.CANCELLED,
                        detail=f"Device '{d_id}' revoked before execution",
                    )
                raise HTTPException(status_code=401, detail="Device credential revoked before execution.")

        # Single-use confirmation consumption + revocation check immediately before execution (JAR-046 / JAR-057)
        try:
            permission_manager.consume_approved_confirmation(
                confirmation_id,
                expected_tool=confirmation.tool_name,
                expected_args=confirmation.args,
                principal_id=confirmation.principal_id or principal_id,
            )
        except PermissionError as perm_err:
            if action_rec:
                action_lifecycle.transition(
                    action_rec.action_id,
                    ActionState.CANCELLED,
                    detail=str(perm_err),
                )
            status_code = 401 if "revoked" in str(perm_err).lower() else 409
            raise HTTPException(status_code=status_code, detail=str(perm_err))

        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast)
        try:
            run_result = await tool_registry.run_tool(
                confirmation.tool_name,
                confirmation.args,
                broadcast=manager.broadcast,
                auto_approved=True,
                action_id=action_rec.action_id if action_rec else None,
                operation_id=action_rec.operation_id if action_rec else None,
                session_id=confirmation.session_id or eff_session,
                principal_id=confirmation.principal_id or principal_id,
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
async def get_tools_audit(limit: int = 50, tool: Optional[str] = None, request: Request = None):
    """Retrieve the recent tool action audit log with sensitive parameters redacted and principal scoped."""
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    trail = action_lifecycle.get_audit_trail(limit=limit, tool_name=tool)
    caller = info["principal_id"]
    if caller != "desktop:loopback":
        from app.core import device_trust
        filtered = []
        for entry in trail:
            sess = entry.get("session_id")
            if sess:
                allowed, _, _ = authorize_session_request(request, sess)
                if not allowed:
                    continue
            else:
                ok, _ = device_trust.check_principal_device_policy(caller, target_owner="desktop:loopback")
                if not ok:
                    continue
            filtered.append(entry)
        trail = filtered
    return {"audit_log": trail}


@router.get("/tools/actions/{action_id}")
async def get_tool_action(action_id: str, request: Request = None):
    """Retrieve full lifecycle history of a specific tool execution action."""
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    rec = action_lifecycle.get_action(action_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found")
    data = rec.to_dict()
    caller = info["principal_id"]
    if caller != "desktop:loopback" and data.get("session_id"):
        allowed, _, reason = authorize_session_request(request, data.get("session_id"))
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Action access denied ({reason}).")
    return data

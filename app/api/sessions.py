"""
app/api/sessions.py - Session and History Management Endpoints.
"""

import re
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.network_security import authorize_session_request, resolve_request_principal

try:
    from app.memory import (
        get_history,
        get_all_history,
        list_sessions,
        list_previous_sessions,
        export_session_markdown,
        clear_session_history,
        log_event,
        validate_history_limit,
    )
except ImportError:
    from memory import (
        get_history,
        get_all_history,
        list_sessions,
        list_previous_sessions,
        export_session_markdown,
        clear_session_history,
        log_event,
        validate_history_limit,
    )

try:
    from app.research import research_engine
except ImportError:
    import research_engine

router = APIRouter(tags=["sessions"])


class ClearRequest(BaseModel):
    session_id: str = Field(..., max_length=128)


@router.get("/history")
async def history(session_id: Optional[str] = None, limit: int = 50, request: Request = None):
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        safe_limit = validate_history_limit(limit, default=50, min_limit=1, max_limit=100)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if session_id:
        if request is not None:
            allowed, _, reason = authorize_session_request(request, session_id, required_scope="sessions")
            if not allowed:
                raise HTTPException(status_code=403, detail=f"Session history access denied ({reason}).")
        messages = get_history(session_id, limit=safe_limit)
    else:
        messages = get_all_history(limit=safe_limit)
        if request is not None and info["principal_id"] != "desktop:loopback":
            from app.core import device_trust
            sess_ids = {m.get("session_id") for m in messages if m.get("session_id")}
            allowed_sessions = device_trust.authorize_sessions_batch(
                info["principal_id"], sess_ids, required_scope="sessions"
            )
            messages = [m for m in messages if m.get("session_id") in allowed_sessions]
    return {"messages": messages, "count": len(messages)}


@router.get("/sessions")
async def sessions(request: Request = None):
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    all_sessions = list_sessions()
    if request is not None and info["principal_id"] != "desktop:loopback":
        from app.core import device_trust
        sess_ids = {s.get("session_id") or s.get("id") for s in all_sessions if (s.get("session_id") or s.get("id"))}
        allowed_sessions = device_trust.authorize_sessions_batch(
            info["principal_id"], sess_ids, required_scope="sessions"
        )
        all_sessions = [s for s in all_sessions if (s.get("session_id") or s.get("id")) in allowed_sessions]
    return {"sessions": all_sessions}


@router.get("/sessions/previous")
async def sessions_previous(exclude_session_id: Optional[str] = None, limit: int = 50, request: Request = None):
    """Chat History popup data source. Reuses the existing sessions/
    conversations tables — no new storage. `exclude_session_id` is the
    frontend's own live sessionId, so the CURRENT conversation (already
    shown in the right-side Chats panel) never appears twice."""
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        safe_limit = validate_history_limit(limit, default=50, min_limit=1, max_limit=100)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    prev = list_previous_sessions(exclude_session_id=exclude_session_id, limit=safe_limit)
    if request is not None and info["principal_id"] != "desktop:loopback":
        from app.core import device_trust
        sess_ids = {s.get("session_id") for s in prev if s.get("session_id")}
        allowed_sessions = device_trust.authorize_sessions_batch(
            info["principal_id"], sess_ids, required_scope="sessions"
        )
        prev = [s for s in prev if s.get("session_id") in allowed_sessions]
    return {"sessions": prev}


@router.get("/sessions/{session_id}/export")
async def export_session(session_id: str, request: Request = None):
    """Download a session's full history as a readable .md transcript
    (memory.export_session_markdown) — a real, keepable record of a
    conversation, not just something stuck in the sqlite file."""
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if request is not None:
        allowed, _, reason = authorize_session_request(request, session_id, required_scope="sessions")
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Session export denied ({reason}).")
    markdown = export_session_markdown(session_id)
    if markdown is None:
        raise HTTPException(status_code=404, detail=f"No session found with id '{session_id}'")
    return Response(
        content=markdown,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="jarvis-{session_id}.md"'},
    )


@router.get("/sessions/{session_id}/research/report")
async def export_research_report(session_id: str, request: Request = None):
    """Download the latest structured research report for this session."""
    info = resolve_request_principal(request) if request else {"authenticated": True, "principal_id": "desktop:loopback"}
    if not info["authenticated"]:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if request is not None:
        allowed, _, reason = authorize_session_request(request, session_id, required_scope="sessions")
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Session research export denied ({reason}).")
    session_data = research_engine.get_session_research(session_id)
    if not session_data or not session_data.get("report_markdown"):
        raise HTTPException(status_code=404, detail=f"No research report found for session '{session_id}'")
    topic_slug = re.sub(r'[^a-zA-Z0-9_\-]+', '_', session_data.get("topic", "research")[:30]).strip("_")
    return Response(
        content=session_data["report_markdown"],
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="research_{topic_slug}.md"'},
    )


@router.post("/sessions/clear")
async def clear_history(request: ClearRequest, http_req: Request = None):
    """Deletes the named session's own stored messages (a real,
    permanent clear for that conversation) and nothing else.
    """
    clean_sess = request.session_id.strip()
    if not clean_sess:
        raise HTTPException(status_code=400, detail="session_id cannot be empty")
    if http_req is not None:
        allowed, _, reason = authorize_session_request(http_req, clean_sess, required_scope="sessions")
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Session clear denied ({reason}).")
    clear_session_history(clean_sess)
    log_event("clear", f"History cleared for session {clean_sess}")
    return {
        "status": "cleared",
        "session_id": clean_sess,
    }

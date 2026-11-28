"""
app/api/sessions.py - Session and History Management Endpoints.
"""

import re
from typing import Optional

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

try:
    from app.memory import (
        get_history,
        get_all_history,
        list_sessions,
        list_previous_sessions,
        export_session_markdown,
        clear_session_history,
        log_event,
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
    )

try:
    from app.research import research_engine
except ImportError:
    import research_engine

router = APIRouter(tags=["sessions"])


class ClearRequest(BaseModel):
    session_id: str = Field(..., max_length=128)


@router.get("/history")
async def history(session_id: Optional[str] = None, limit: int = 50):
    if session_id:
        messages = get_history(session_id, limit=limit)
    else:
        messages = get_all_history(limit=limit)
    return {"messages": messages, "count": len(messages)}


@router.get("/sessions")
async def sessions():
    return {"sessions": list_sessions()}


@router.get("/sessions/previous")
async def sessions_previous(exclude_session_id: Optional[str] = None, limit: int = 50):
    """Chat History popup data source. Reuses the existing sessions/
    conversations tables — no new storage. `exclude_session_id` is the
    frontend's own live sessionId, so the CURRENT conversation (already
    shown in the right-side Chats panel) never appears twice."""
    return {"sessions": list_previous_sessions(exclude_session_id=exclude_session_id, limit=limit)}


@router.get("/sessions/{session_id}/export")
async def export_session(session_id: str):
    """Download a session's full history as a readable .md transcript
    (memory.export_session_markdown) — a real, keepable record of a
    conversation, not just something stuck in the sqlite file."""
    markdown = export_session_markdown(session_id)
    if markdown is None:
        raise HTTPException(status_code=404, detail=f"No session found with id '{session_id}'")
    return Response(
        content=markdown,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="jarvis-{session_id}.md"'},
    )


@router.get("/sessions/{session_id}/research/report")
async def export_research_report(session_id: str):
    """Download the latest structured research report for this session."""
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
async def clear_history(request: ClearRequest):
    """Deletes the named session's own stored messages (a real,
    permanent clear for that conversation) and nothing else.
    """
    clear_session_history(request.session_id)
    log_event("clear", f"History cleared for session {request.session_id}")
    return {
        "status": "cleared",
        "session_id": request.session_id,
    }

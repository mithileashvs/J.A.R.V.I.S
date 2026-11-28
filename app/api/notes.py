"""
app/api/notes.py - Note Management and Android Companion Sync Endpoints.
"""

import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

try:
    from app.memory.notes import list_notes, get_note, create_or_update_note, delete_note
except ImportError:
    from memory import list_notes, get_note, create_or_update_note, delete_note

router = APIRouter(tags=["notes"])


class NotePayload(BaseModel):
    id: Optional[str] = None
    title: str
    content: str = ""
    is_pinned: bool = False
    is_archived: bool = False
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class NoteUpdatePayload(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    is_pinned: Optional[bool] = None
    is_archived: Optional[bool] = None
    updated_at: Optional[str] = None


class NotesBatchSyncPayload(BaseModel):
    notes: list[NotePayload]


@router.get("/notes")
@router.get("/api/notes")
async def api_list_notes(
    request: Request,
    include_archived: bool = True,
    limit: int = 100,
):
    notes = list_notes(include_archived=include_archived, limit=limit)
    return {"status": "ok", "notes": notes, "count": len(notes)}


@router.get("/notes/{note_id}")
@router.get("/api/notes/{note_id}")
async def api_get_note(note_id: str, request: Request):
    note = get_note(note_id)
    if not note:
        raise HTTPException(status_code=404, detail=f"Note with id '{note_id}' not found")
    return {"status": "ok", "note": note}


@router.post("/notes")
@router.post("/api/notes")
async def api_create_or_update_note(payload: NotePayload, request: Request):
    note_id = payload.id or f"note_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
    note = create_or_update_note(
        note_id=note_id,
        title=payload.title,
        content=payload.content,
        is_pinned=payload.is_pinned,
        is_archived=payload.is_archived,
        created_at=payload.created_at,
        updated_at=payload.updated_at,
    )
    return {"status": "ok", "note": note}


@router.put("/notes/{note_id}")
@router.put("/api/notes/{note_id}")
async def api_update_note(note_id: str, payload: NoteUpdatePayload, request: Request):
    existing = get_note(note_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"Note with id '{note_id}' not found")

    updated = create_or_update_note(
        note_id=note_id,
        title=payload.title if payload.title is not None else existing["title"],
        content=payload.content if payload.content is not None else existing["content"],
        is_pinned=payload.is_pinned if payload.is_pinned is not None else existing["is_pinned"],
        is_archived=payload.is_archived if payload.is_archived is not None else existing["is_archived"],
        created_at=existing["created_at"],
        updated_at=payload.updated_at or datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    )
    return {"status": "ok", "note": updated}


@router.delete("/notes/{note_id}")
@router.delete("/api/notes/{note_id}")
async def api_delete_note(note_id: str, request: Request):
    deleted = delete_note(note_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Note with id '{note_id}' not found")
    return {"status": "ok", "deleted": True, "note_id": note_id}


@router.post("/notes/sync")
@router.post("/api/notes/sync")
async def api_sync_notes_batch(payload: NotesBatchSyncPayload, request: Request):
    synced_notes = []
    for item in payload.notes:
        n_id = item.id or f"note_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        res = create_or_update_note(
            note_id=n_id,
            title=item.title,
            content=item.content,
            is_pinned=item.is_pinned,
            is_archived=item.is_archived,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )
        synced_notes.append(res)
    return {"status": "ok", "synced": len(synced_notes), "notes": synced_notes}

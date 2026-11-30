"""
app/api/memory.py - Phase 5 & P1 Unified Memory Endpoints.
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

try:
    from app.memory import unified_memory, validate_history_limit
    from app.memory.unified_memory import MemoryCategory, SUBCATEGORY_MAP
except ImportError:
    import unified_memory
    from memory import validate_history_limit
    from unified_memory import MemoryCategory, SUBCATEGORY_MAP

router = APIRouter(tags=["memory"])


class SaveMemoryRequest(BaseModel):
    category: str
    content: str
    key: Optional[str] = None
    confidence: float = 1.0
    source: str = "user"
    metadata: dict = {}
    expires_at: Optional[str] = None
    subcategory: Optional[str] = None
    user_id: Optional[str] = None
    session_id: Optional[str] = None


@router.get("/memory/unified")
async def get_unified_memories(
    query: str = "",
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    user_id: Optional[str] = None,
    session_id: Optional[str] = None,
    limit: int = 20,
):
    """Retrieve memories weighted by relevance, recency, and confidence with user/session isolation."""
    try:
        safe_limit = validate_history_limit(limit, default=20, min_limit=1, max_limit=100)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    memories = unified_memory.search_memories(
        query=query,
        category=category,
        subcategory=subcategory,
        user_id=user_id,
        session_id=session_id,
        limit=safe_limit,
    )
    return {"memories": [m.to_dict() for m in memories]}


@router.get("/memory/unified/context")
async def get_unified_memory_context(
    query: str = "",
    session_id: Optional[str] = None,
    user_id: str = "default_user",
    max_tokens: int = 500,
):
    """Inspect centralized memory-context assembly and telemetry for a given query."""
    try:
        safe_max_tokens = max(50, min(int(max_tokens or 500), 2000))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="max_tokens must be an integer between 50 and 2000")
    result = unified_memory.assemble_context(
        query=query,
        session_id=session_id,
        user_id=user_id,
        max_tokens=safe_max_tokens,
    )
    res_dict = result.to_dict()
    res_dict["text"] = result.text
    res_dict["items"] = [m.to_dict() for m in result.items]
    return res_dict


@router.post("/memory/unified")
async def save_unified_memory(request: SaveMemoryRequest):
    """Save or upsert a memory item with credential redaction, subcategory mapping, and conflict resolution."""
    meta = dict(request.metadata or {})
    if request.subcategory:
        meta["subcategory"] = request.subcategory
    if request.user_id:
        meta["user_id"] = request.user_id
    if request.session_id:
        meta["session_id"] = request.session_id

    req_cat = request.category.lower()
    actual_subcat = request.subcategory
    if req_cat in SUBCATEGORY_MAP:
        actual_subcat = actual_subcat or req_cat
        meta["subcategory"] = actual_subcat
        req_cat = SUBCATEGORY_MAP[req_cat]

    if req_cat == MemoryCategory.SEMANTIC.value and request.key:
        item = unified_memory.upsert_semantic_fact(
            key=request.key,
            content=request.content,
            confidence=request.confidence,
            source=request.source,
            metadata=meta,
            subcategory=actual_subcat,
            user_id=request.user_id,
            session_id=request.session_id,
        )
    else:
        item = unified_memory.save_memory(
            category=req_cat,
            content=request.content,
            key=request.key,
            confidence=request.confidence,
            source=request.source,
            metadata=meta,
            expires_at=request.expires_at,
            subcategory=actual_subcat,
            user_id=request.user_id,
            session_id=request.session_id,
        )
    return {"status": "ok", "memory": item.to_dict()}


@router.delete("/memory/unified/{memory_id}")
async def delete_unified_memory(memory_id: str):
    """Delete a memory item by ID."""
    deleted = unified_memory.delete_memory(memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"status": "ok", "deleted": True}


@router.delete("/memory/unified/category/{category}")
async def clear_memory_category(category: str):
    """Purge all memories within a specified category."""
    count = unified_memory.clear_category(category)
    return {"status": "ok", "cleared_count": count}

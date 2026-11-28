"""
app/conversation/handlers/notes_handler.py - Handler for natural language notes and fact ingestion.
"""

import re
import time
from datetime import datetime, timezone
from typing import Optional, Any

from app.conversation.turn_context import TurnResult
from app.conversation.turn_helpers import _extract_semantic_key
from app.memory.unified_memory import unified_memory, classify_memory_subcategory
from app.memory import save_message
from app.ws.manager import manager
from app.ai.persona import say


async def handle_notes_turn(
    raw_message: str,
    session_id: str,
    user_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    skip_user_save: bool = False,
) -> Optional[TurnResult]:
    """Check if message is a note/memory fact update and handle it."""
    clean_msg = raw_message.strip()
    _remember_match = re.match(
        r"^(?:please\s+)?(?:remember\s+(?:that\s+|:\s*)?|note\s+(?:that\s+|:\s*)?|save\s+to\s+memory\s*:\s*)(.+)$",
        clean_msg,
        re.IGNORECASE,
    )
    _switch_match = re.search(
        r"\b(?:have\s+|am\s+)?(?:switched|switching|migrated|migrating|changed|moving|moved)\s+(?:from\s+([a-zA-Z0-9+#\.\-]+)\s+)?to\s+([a-zA-Z0-9+#\.\-]+)\s+for\s+(?:this|the|my|that)\s+project\b",
        clean_msg,
        re.IGNORECASE,
    )
    _status_match = re.search(
        r"\b(?:this|that|my)\s+project\s+is\s+(no\s+longer\s+active|inactive|cancelled|canceled|closed|on\s+hold|paused|completed|finished|shelved|done|archived)\b",
        clean_msg,
        re.IGNORECASE,
    )

    if _remember_match:
        fact_content = _remember_match.group(1).strip()
        lower_fact = fact_content.lower()
        subcat = classify_memory_subcategory(fact_content)

        key_slug = _extract_semantic_key(lower_fact, fallback="user_fact")
        meta = {"subcategory": subcat, "user_id": user_id}
        if subcat == "projects":
            meta["status"] = "active"

        saved_item = unified_memory.upsert_semantic_fact(
            key=key_slug,
            content=fact_content,
            confidence=1.0,
            source="user",
            metadata=meta,
            subcategory=subcat,
            user_id=user_id,
        )
        reply = say("remembered", fact=saved_item.content)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        if not skip_user_save:
            save_message(session_id, "user", raw_message)
            await manager.broadcast({
                "type": "message", "role": "user", "content": raw_message,
                "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            })
        save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
        await manager.broadcast({
            "type": "message",
            "role": "assistant",
            "content": reply,
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "timings": timings,
            "trace_id": trace_id,
        })
        return TurnResult(
            response=reply,
            session_id=session_id,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            timings=timings,
            trace_id=trace_id,
        )

    elif _switch_match:
        from_lang = _switch_match.group(1)
        to_lang = _switch_match.group(2)
        proj_memories = unified_memory.search_memories(query="project", subcategory="projects", user_id=user_id, limit=5)
        target_item = next((m for m in proj_memories if m.metadata.get("status") != "inactive"), None) or (proj_memories[0] if proj_memories else None)

        target_key = target_item.key if target_item else "active_project"
        prev_content = target_item.content if target_item else "Current project"

        switch_desc = f"switched from {from_lang} to {to_lang}" if from_lang else f"using {to_lang}"
        if "(" in prev_content:
            base_desc = prev_content.split("(")[0].strip()
        else:
            base_desc = prev_content.rstrip(".")
        updated_content = f"{base_desc} ({switch_desc})."

        meta = (target_item.metadata if target_item else {}) or {}
        meta.update({
            "subcategory": "projects",
            "user_id": user_id,
            "status": "active",
            "tech_stack": to_lang,
        })
        if from_lang:
            meta["previous_stack"] = from_lang

        saved_item = unified_memory.upsert_semantic_fact(
            key=target_key,
            content=updated_content,
            confidence=1.0,
            source="user",
            metadata=meta,
            subcategory="projects",
            user_id=user_id,
        )
        proj_name = target_key.replace("_", " ")
        reply = f"Updated your {proj_name} notes: {switch_desc}."
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        if not skip_user_save:
            save_message(session_id, "user", raw_message)
            await manager.broadcast({
                "type": "message", "role": "user", "content": raw_message,
                "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            })
        save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
        await manager.broadcast({
            "type": "message",
            "role": "assistant",
            "content": reply,
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "timings": timings,
            "trace_id": trace_id,
        })
        return TurnResult(
            response=reply,
            session_id=session_id,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            timings=timings,
            trace_id=trace_id,
        )

    elif _status_match:
        new_status = _status_match.group(1).lower()
        proj_memories = unified_memory.search_memories(query="project", subcategory="projects", user_id=user_id, limit=5)
        target_item = next((m for m in proj_memories if m.metadata.get("status") != "inactive"), None) or (proj_memories[0] if proj_memories else None)

        target_key = target_item.key if target_item else "active_project"
        prev_content = target_item.content if target_item else "Current project"

        base_desc = prev_content.split("(")[0].strip().rstrip(".")
        stack_info = ""
        if target_item and target_item.metadata.get("tech_stack"):
            stack_info = f"; previously used {target_item.metadata['tech_stack']}"
        updated_content = f"{base_desc} (status: {new_status}{stack_info})."

        meta = (target_item.metadata if target_item else {}) or {}
        meta.update({
            "subcategory": "projects",
            "user_id": user_id,
            "status": "inactive" if any(w in new_status for w in ("inactive", "no longer active", "closed", "cancelled", "done", "finished")) else new_status,
        })

        saved_item = unified_memory.upsert_semantic_fact(
            key=target_key,
            content=updated_content,
            confidence=1.0,
            source="user",
            metadata=meta,
            subcategory="projects",
            user_id=user_id,
        )
        proj_name = target_key.replace("_", " ")
        reply = f"Marked {proj_name} as {new_status}."
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        if not skip_user_save:
            save_message(session_id, "user", raw_message)
            await manager.broadcast({
                "type": "message", "role": "user", "content": raw_message,
                "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            })
        save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
        await manager.broadcast({
            "type": "message",
            "role": "assistant",
            "content": reply,
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "timings": timings,
            "trace_id": trace_id,
        })
        return TurnResult(
            response=reply,
            session_id=session_id,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            timings=timings,
            trace_id=trace_id,
        )

    return None

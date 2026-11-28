"""
app/conversation/handlers/documents_handler.py - Handler for document QA and multi-document comparison.
"""

import os
import time
import logging
import asyncio
from datetime import datetime, timezone
from typing import Optional, Any

from app.conversation.turn_context import TurnResult
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.memory import save_message, log_event
from app.ai.persona import say
import document_intelligence
from app.core import entity_resolver

logger = logging.getLogger(__name__)


async def handle_document_followup(
    raw_message: str,
    effective_message: str,
    session_id: str,
    cached_doc: Optional[dict],
    cached_docs: list,
    entity: Any,
    history: list,
    memory_context: Optional[Any],
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    ask_ollama_fn: Any,
) -> Optional[TurnResult]:
    """Check if message is a follow-up about uploaded document(s) and handle it."""
    if not ((cached_doc or cached_docs) and entity.entity_type in (entity_resolver.DOCUMENT, entity_resolver.FILE)):
        return None

    await state_manager.set_state(JarvisState.THINKING, manager.broadcast, detail="Re-reading the document...")

    # Check for multi-document comparison query (Requirement 3.7)
    is_multi_doc_query = (
        len(cached_docs) > 1 and
        any(w in effective_message.lower() for w in ("compare", "both", "all files", "all papers", "all documents", "relate", "difference", "similarity", "contrast", "across the documents", "between the"))
    )
    if is_multi_doc_query:
        prompt = document_intelligence.build_multi_document_comparison_prompt(raw_message, cached_docs)
    else:
        # Single document: find best match among cached_docs if named
        target_doc = cached_doc
        for d in cached_docs:
            fn = d.get("filename", "").lower()
            if fn and (fn in effective_message.lower() or os.path.splitext(fn)[0].lower() in effective_message.lower()):
                target_doc = d
                break

        chunks = (target_doc or {}).get("chunks") or []
        doc_id = (target_doc or {}).get("id")

        fts_chunks = []
        if doc_id:
            try:
                from app.memory import document_store
                fts_chunks = document_store.search_document_chunks_fts(doc_id, raw_message, top_k=4)
            except Exception as e:
                logger.warning(f"[documents_handler] FTS chunk search failed: {e}")

        if fts_chunks:
            relevant = fts_chunks
        else:
            if not chunks and target_doc and target_doc.get("text"):
                chunks = document_intelligence.chunk_document(target_doc["text"])
            relevant = document_intelligence.retrieve_relevant_chunks(raw_message, chunks or [])

        prompt = document_intelligence.build_document_qa_prompt(
            raw_message,
            (target_doc or {}).get("filename", "document"),
            (target_doc or {}).get("classification", "Document"),
            relevant,
        )

    try:
        t_model_start = time.perf_counter()
        reply = await asyncio.to_thread(ask_ollama_fn, f"{raw_message}\n\n{prompt}", history[:-1] if history else [], None, memory_context)
        timings["model_inference_ms"] = round((time.perf_counter() - t_model_start) * 1000, 2)
    except Exception as e:
        log_event("error", f"Document follow-up failed: {e}")
        reply = say("err_document_failed", error=str(e))
    finally:
        await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)

    timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
    save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
    await manager.broadcast({
        "type": "message", "role": "assistant", "content": reply,
        "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        "timings": timings, "trace_id": trace_id,
    })
    return TurnResult(
        response=reply, session_id=session_id,
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        timings=timings, trace_id=trace_id,
    )

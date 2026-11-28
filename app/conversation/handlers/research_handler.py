"""
app/conversation/handlers/research_handler.py - Handler for web search and research intents.
"""

import re
import time
from datetime import datetime, timezone
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.conversation.turn_context import TurnResult
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.memory import save_message
try:
    from app.research import research_engine
except ImportError:
    import research_engine
try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry
try:
    from app.conversation import context_engine
except ImportError:
    import context_engine


async def handle_web_search(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.WEB_SEARCH requests."""
    query = (intent_result.raw or {}).get("query")
    if not query:
        clean_q = re.sub(
            r"^(?:search(?:\s+the\s+web|\s+online|\s+google)?\s+(?:for\s+)?|google\s+|browse\s+for\s+)",
            "",
            user_message,
            flags=re.IGNORECASE,
        ).strip(" .!?")
        query = clean_q or None
    if not query or query.lower() in ("it", "this", "that", "something"):
        return "What should I search for?"
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Searching web for '{query}'...")
    outcome = await tool_registry.run_tool("search_web", {"query": query}, broadcast=manager.broadcast)
    if outcome.get("status") != "ok":
        return f"Could not complete search: {outcome.get('message')}"
    context_engine.context_engine.record_action(session_id, f"Searched web for: {query}")
    return str(outcome.get("result"))


async def handle_research(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.RESEARCH requests."""
    from app.pipeline import ask_ollama
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Conducting research...")
    research_res = await research_engine.run_research(
        user_message,
        session_id=session_id,
        llm_fn=ask_ollama,
    )
    return research_res.to_response_text()


async def handle_research_followup(
    effective_message: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Check for and answer multi-turn research follow-up questions."""
    if research_engine.is_research_followup(effective_message):
        research_ans = research_engine.answer_followup(session_id, effective_message)
        if research_ans:
            timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
            save_message(session_id, "assistant", research_ans, metadata={"timings": timings, "trace_id": trace_id})
            await manager.broadcast({
                "type": "message", "role": "assistant", "content": research_ans,
                "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                "timings": timings, "trace_id": trace_id,
            })
            return TurnResult(
                response=research_ans, session_id=session_id,
                timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                timings=timings, trace_id=trace_id,
            )
    return None

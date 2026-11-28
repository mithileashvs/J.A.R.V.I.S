"""
app/conversation/handlers/memory_handler.py - Handler for Intent.PROJECT_MEMORY.
"""

from typing import Optional, Any
from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.conversation.context_manager import context_manager
from app.conversation.turn_helpers import _extract_search_terms
from app.ai.persona import say
try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry


async def handle_project_memory(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.PROJECT_MEMORY requests."""
    ctx = context_manager.gather(session_id=session_id)
    if not ctx.active_project_path:
        return say("no_active_project")
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Searching project memory...")
    search_terms = _extract_search_terms(user_message)
    seen_ids = set()
    merged_facts = []
    for term in search_terms:
        outcome = await tool_registry.run_tool(
            "project_memory_search",
            {"project_path": ctx.active_project_path, "query": term},
            broadcast=manager.broadcast,
        )
        if outcome.get("status") != "ok":
            return f"Could not search project memory: {outcome.get('message')}"
        for fact in outcome["result"]:
            if fact["id"] not in seen_ids:
                seen_ids.add(fact["id"])
                merged_facts.append(fact)
    if not merged_facts:
        return "No matches in this project's notes."
    lines = "\n".join(f"- {f['content']}" for f in merged_facts[:10])
    return f"Project notes:\n{lines}"

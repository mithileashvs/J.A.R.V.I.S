"""
app/conversation/handlers/study_handler.py - Handler for DSA and interview/viva study intents.
"""

import asyncio
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.memory import get_history
from app.conversation.turn_helpers import _extract_topic
try:
    from app.core import llm_orchestrator, session_context
except ImportError:
    import llm_orchestrator, session_context
try:
    from app.assistants import cse_assistant, study_assistant
except ImportError:
    from assistants import cse_assistant, study_assistant


async def handle_dsa(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.DSA requests."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Thinking it through...")
    history = get_history(session_id, limit=20)
    ctx_block = session_context.context_to_prompt_block(session_id)
    if memory_context and getattr(memory_context, "text", "") and "# Recalled Facts" not in (ctx_block or ""):
        ctx_block = f"{ctx_block}\n\n{memory_context.text}" if ctx_block else memory_context.text

    static_answer = cse_assistant.try_static_answer(user_message)
    if static_answer:
        return static_answer
    return await asyncio.to_thread(
        llm_orchestrator.run, cse_assistant.build_system_prompt(), user_message, history, ctx_block,
    )


async def handle_interview(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.INTERVIEW (viva/interview questions)."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Thinking it through...")
    history = get_history(session_id, limit=20)
    ctx_block = session_context.context_to_prompt_block(session_id)
    if memory_context and getattr(memory_context, "text", "") and "# Recalled Facts" not in (ctx_block or ""):
        ctx_block = f"{ctx_block}\n\n{memory_context.text}" if ctx_block else memory_context.text

    topic = _extract_topic(user_message)
    system_prompt = study_assistant.viva_questions_prompt(topic or "the current topic")
    return await asyncio.to_thread(
        llm_orchestrator.run, system_prompt, user_message, history, ctx_block,
    )

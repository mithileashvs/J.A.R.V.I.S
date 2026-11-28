"""
app/conversation/handlers/debug_handler.py - Handler for Intent.DEBUG.
"""

from typing import Optional, Any
from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.conversation.context_manager import context_manager

try:
    from app.conversation import context_engine
except ImportError:
    import context_engine

try:
    from app.core import debug_mode as debug_mode_module
except ImportError:
    import debug_mode as debug_mode_module

try:
    from app.assistants import developer_assistant
except ImportError:
    try:
        import developer_assistant
    except ImportError:
        developer_assistant = None


async def handle_debug(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.DEBUG."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Starting investigation...")
    investigation = debug_mode_module.Investigation()
    result = await investigation.run(user_message, session_id=session_id, broadcast_state=manager.broadcast)
    if result.diagnosis is None:
        return "Looked into it, but could not form a diagnosis. Point me at a specific file or error?"
    context_engine.context_engine.record_action(session_id, "Ran a debug investigation")
    # A cancelled/step-or-timeout-exhausted investigation gets
    # the Phase 4 "INVESTIGATION INCOMPLETE" report (evidence
    # collected so far + ranked hypotheses + a concrete next
    # step) rather than presenting result.diagnosis's
    # placeholder text as if it were a real finding.
    if result.stopped_reason and (result.cancelled or "budget exhausted" in result.stopped_reason):
        return result.to_incomplete_text()
    diagnosis_text = result.diagnosis.to_text()
    context_engine.context_engine.record_error(session_id, diagnosis_text[:400], source="debug_mode")
    target_f = debug_mode_module.guess_target_file(user_message, context_manager.gather(session_id=session_id))
    if developer_assistant:
        developer_assistant.store_session_investigation(session_id, result.diagnosis, target_file=target_f, user_query=user_message)
    return diagnosis_text

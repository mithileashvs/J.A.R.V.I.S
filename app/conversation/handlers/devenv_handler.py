"""
app/conversation/handlers/devenv_handler.py - Handler for developer mode and code generation.
"""

import asyncio
import time
from datetime import datetime, timezone
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.conversation.turn_context import TurnResult
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
try:
    from app.ai import model_selector
except ImportError:
    import model_selector
from app.ai.reasoning_sanitizer import strip_reasoning_traces
from app.conversation.context_manager import context_manager
from app.ai.persona import say
from app.memory import save_message

try:
    from app.conversation import context_engine
except ImportError:
    import context_engine
try:
    from app.assistants import developer_assistant
except ImportError:
    from assistants import developer_assistant
try:
    from app.core import debug_mode as debug_mode_module
except ImportError:
    import debug_mode as debug_mode_module
try:
    from app.core import session_context
except ImportError:
    import session_context


async def handle_code_generation(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.CODE_GENERATION requests."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Writing the code...")
    selected_model = model_selector.select_model(Intent.CODE_GENERATION)
    try:
        from app.ai.llm_orchestrator import call_llm_with_fallback
        response_text = await asyncio.to_thread(
            call_llm_with_fallback,
            messages=[{
                "role": "system",
                "content": (
                    "Write clean, correct, working code for the user's request. "
                    "Put the code in a fenced Markdown code block with the correct "
                    "language tag. Follow the code with a short (1-3 sentence) plain-"
                    "English explanation of how it works — do not pad this with filler."
                ),
            }, {
                "role": "user", "content": user_message,
            }],
            model=selected_model,
            temperature=0.2,
        )
        context_engine.context_engine.record_action(session_id, "Generated new code from scratch")
        return strip_reasoning_traces(response_text)
    except Exception as e:
        return say("err_generic", error=f"trouble generating: {e}")


async def handle_developer_mode(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.DEVELOPER_MODE requests."""
    if developer_assistant.wants_to_exit_developer_mode(user_message):
        session_context.update_context(session_id, mode="general")
        return "Exiting developer mode."

    session_context.update_context(session_id, mode="developer")
    if not developer_assistant.wants_investigation(user_message):
        return "Developer mode active. What should I debug?"

    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Entering developer mode...")
    investigation = debug_mode_module.Investigation()
    result = await investigation.run(user_message, session_id=session_id, broadcast_state=manager.broadcast)
    if result.diagnosis is None:
        return "Developer mode active — no diagnosis yet. Point me at a file or error?"
    report = developer_assistant.format_diagnosis_as_developer_report(result.diagnosis)
    target_f = debug_mode_module.guess_target_file(user_message, context_manager.gather(session_id=session_id))
    developer_assistant.store_session_investigation(session_id, result.diagnosis, target_file=target_f, user_query=user_message, report=report)
    return report.to_text()


async def handle_developer_investigation_followup(
    effective_message: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Check if message is an investigation follow-up and handle it."""
    if developer_assistant.is_investigation_followup(effective_message):
        followup_ans = developer_assistant.answer_investigation_followup(session_id, effective_message)
        if followup_ans:
            timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
            save_message(session_id, "assistant", followup_ans, metadata={"timings": timings, "trace_id": trace_id})
            await manager.broadcast({
                "type": "message", "role": "assistant", "content": followup_ans,
                "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                "timings": timings, "trace_id": trace_id,
            })
            return TurnResult(
                response=followup_ans, session_id=session_id,
                timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                timings=timings, trace_id=trace_id,
            )
    return None

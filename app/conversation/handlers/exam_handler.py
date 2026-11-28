"""
app/conversation/handlers/exam_handler.py - Handler for study sessions, exam prep, and quizzes.
"""

import re
import asyncio
import time
from datetime import datetime, timezone
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.conversation.turn_context import TurnResult
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.memory import get_history, save_message, log_event
from app.automation.workflow_engine import workflow_engine, WorkflowStatus
from app.conversation.turn_helpers import _extract_topic
try:
    from app.core import llm_orchestrator, session_context
except ImportError:
    import llm_orchestrator, session_context
try:
    from app.assistants import study_assistant, cse_assistant
except ImportError:
    from assistants import study_assistant, cse_assistant


_STUDY_COMPATIBLE_INTENTS = {
    Intent.STUDY, Intent.DSA, Intent.INTERVIEW, Intent.GENERAL_CHAT,
}


async def handle_study_session_input(
    routed: Intent,
    effective_message: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Check if an active study session workflow is waiting for user input and handle it."""
    _active_wf = workflow_engine.latest_for_session(session_id)
    if not (
        _active_wf is not None
        and _active_wf.status == WorkflowStatus.WAITING_FOR_USER
        and _active_wf.kind == "study_session"
    ):
        return None

    if routed in _STUDY_COMPATIBLE_INTENTS:
        try:
            result = await workflow_engine.provide_input(_active_wf.id, effective_message, broadcast=manager.broadcast)
        except ValueError:
            result = None
        if result is not None:
            if result.status == WorkflowStatus.WAITING_FOR_USER:
                reply = (result.pending_input or {}).get("prompt", "")
            elif result.status == WorkflowStatus.COMPLETED:
                reply = result.steps[-1].result or result.to_report()
            else:
                reply = (
                    f"The study session didn't finish cleanly "
                    f"({result.stopped_reason or result.status.value}):\n\n{result.to_report()}"
                )
            timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
            save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
            return TurnResult(
                response=reply, session_id=session_id,
                timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                timings=timings, trace_id=trace_id,
            )
    else:
        # A confidently different request arrived while a quiz
        # question was still pending — abandon the stale session
        workflow_engine.cancel(_active_wf.id)
        log_event(
            "workflow_abandoned",
            f"Cancelled pending study_session (session={session_id}) — new message classified as {routed.value}, not a quiz answer.",
        )
    return None


async def handle_study(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.STUDY requests."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Thinking it through...")
    history = get_history(session_id, limit=20)
    ctx_block = session_context.context_to_prompt_block(session_id)
    if memory_context and getattr(memory_context, "text", "") and "# Recalled Facts" not in (ctx_block or ""):
        ctx_block = f"{ctx_block}\n\n{memory_context.text}" if ctx_block else memory_context.text

    lower = user_message.lower()
    topic = _extract_topic(user_message)

    _has_teach_verb = bool(re.search(r"\bteach\b", lower))
    _has_quiz_verb = bool(re.search(r"\bquiz(?:zes|zing)?\b", lower))
    if "study session" in lower or _has_quiz_verb:
        rounds_match = re.search(r"(\d+)\s*round", lower)
        rounds = int(rounds_match.group(1)) if rounds_match else 3

        include_teach = "study session" in lower or _has_teach_verb
        effective_topic = topic
        if not effective_topic and _has_quiz_verb and not include_teach:
            recent_topics = study_assistant.get_topics(session_id, limit=1)
            if recent_topics:
                effective_topic = recent_topics[0].topic

        level = study_assistant.get_current_level(session_id, effective_topic) if effective_topic else "BEGINNER"
        if effective_topic:
            study_assistant.start_topic(session_id, effective_topic, level=level)

        await state_manager.set_state(
            JarvisState.EXECUTING, manager.broadcast,
            detail="Starting your study session..." if include_teach else "Starting your quiz...",
        )
        wf = workflow_engine.create_workflow(
            "study_session",
            user_request=user_message,
            goal=f"Guided study session on {effective_topic or 'the topic'}",
            session_id=session_id,
            topic=effective_topic,
            rounds=rounds,
            include_teach=include_teach,
            level=level,
        )
        result = await workflow_engine.run(wf.id, broadcast=manager.broadcast)
        if result.status == WorkflowStatus.WAITING_FOR_USER:
            return (result.pending_input or {}).get("prompt", "")
        if result.status == WorkflowStatus.COMPLETED:
            return result.steps[-1].result or result.to_report()
        return (
            f"Could not start study session "
            f"({result.stopped_reason or result.status.value}):\n\n{result.to_report()}"
        )

    if "flashcard" in lower:
        system_prompt = study_assistant.flashcards_prompt(topic or "the current topic")
    elif "viva" in lower or routed == Intent.INTERVIEW:
        system_prompt = study_assistant.viva_questions_prompt(topic or "the current topic")
    elif "revision plan" in lower or "revision timetable" in lower:
        system_prompt = study_assistant.revision_plan_prompt(topic or "the exam")
    elif topic:
        level = study_assistant.get_current_level(session_id, topic)
        study_assistant.start_topic(session_id, topic, level=level)
        system_prompt = study_assistant.teach_prompt(topic, level=level)
    else:
        system_prompt = cse_assistant.build_system_prompt()

    return await asyncio.to_thread(
        llm_orchestrator.run, system_prompt, user_message, history, ctx_block,
    )

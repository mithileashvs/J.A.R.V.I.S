"""
app/conversation/handlers/hackathon_handler.py - Handler for Intent.HACKATHON.
"""

import re
import asyncio
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.automation.workflow_engine import workflow_engine, WorkflowStatus
from app.conversation.turn_helpers import _extract_topic
from app.memory import get_history
try:
    from app.core import llm_orchestrator, session_context
except ImportError:
    import llm_orchestrator, session_context
try:
    from app.assistants import hackathon_assistant
except ImportError:
    from assistants import hackathon_assistant


async def handle_hackathon(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.HACKATHON requests."""
    lower = user_message.lower()
    wants_full_plan = re.search(
        r"\b(plan|build|put together|design|walk me through)\b.*\bhackathon project\b"
        r"|\bhackathon project\b.*\b(plan|end.to.end|from scratch|from start to finish)\b",
        lower,
    )
    if wants_full_plan and hackathon_assistant.classify_request(user_message) is None:
        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Building your hackathon project plan...")
        theme = _extract_topic(user_message)
        team_match = re.search(r"(\d+)\s*(?:person|people|member)", lower)
        team_size = int(team_match.group(1)) if team_match else 3
        wf = workflow_engine.create_workflow(
            "hackathon_project",
            user_request=user_message,
            goal=f"Hackathon project plan{f' — {theme}' if theme else ''}",
            session_id=session_id,
            theme=theme,
            team_size=team_size,
        )
        result = await workflow_engine.run(wf.id, broadcast=manager.broadcast)
        if result.status == WorkflowStatus.COMPLETED:
            return result.steps[-1].result or result.to_report()
        return (
            f"Could not finish hackathon plan "
            f"({result.stopped_reason or result.status.value}):\n\n{result.to_report()}"
        )

    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Working on that...")
    history = get_history(session_id, limit=20)
    system_prompt = hackathon_assistant.dispatch(user_message) or hackathon_assistant.idea_generation_prompt()
    ctx_block = session_context.context_to_prompt_block(session_id)
    return await asyncio.to_thread(
        llm_orchestrator.run, system_prompt, user_message, history, ctx_block,
        num_predict=1500,
    )

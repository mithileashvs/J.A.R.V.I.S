"""
app/conversation/handlers/project_handler.py - Handlers for Intent.PLANNING and Intent.PROJECT_ANALYSIS.
"""

import asyncio
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.conversation.context_manager import context_manager
from app.conversation.turn_helpers import _extract_topic
from app.ai.persona import say

try:
    from app.automation.workflow_engine import workflow_engine, WorkflowStatus
except ImportError:
    from workflow_engine import workflow_engine, WorkflowStatus

try:
    from app.assistants import hackathon_assistant
except ImportError:
    try:
        import hackathon_assistant
    except ImportError:
        hackathon_assistant = None

try:
    from app.core import task_planner
except ImportError:
    try:
        import task_planner
    except ImportError:
        task_planner = None

try:
    from app.memory import get_history
except ImportError:
    from memory import get_history

try:
    from app.core import session_context
except ImportError:
    import session_context

try:
    from app.ai import llm_orchestrator
except ImportError:
    import llm_orchestrator


async def handle_planning(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.PLANNING."""
    lower = user_message.lower()
    # Phase 6 Feature 5 — "prepare my environment" without a
    # hackathon/exam qualifier means an actual dev-environment
    # workflow (workflow_engine.py's "dev_env_prep"), not a
    # static core/task_planner.py plan — it needs to actually
    # look at the project, not just describe generic steps.
    if "hackathon" not in lower and "exam" not in lower and (
        "environment" in lower or "prepare" in lower or "set up" in lower or "setup" in lower
    ):
        ctx = context_manager.gather(session_id=session_id)
        project_path = ctx.active_project_path
        if not project_path:
            return (
                "No active project selected. Which project directory "
                "should I prepare?"
            )
        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Preparing your development environment...")
        wf = workflow_engine.create_workflow(
            "dev_env_prep",
            user_request=user_message,
            goal=f"Development environment preparation for {project_path}",
            project_path=project_path,
            session_id=session_id,
        )
        result = await workflow_engine.run(wf.id, broadcast=manager.broadcast)
        if result.status == WorkflowStatus.WAITING_FOR_PERMISSION:
            plan_text = result.steps[-2].result or ""  # generate_plan's own PROPOSED CHANGES text
            preview = workflow_engine.pending_steps_preview(wf.id)
            actions_text = "\n".join(f"{p['index']}. {p['description']}" for p in preview)
            return (
                f"{plan_text}\n\nRecommended actions:\n\n{actions_text}\n\n"
                "Choose: \"approve 1\" / \"approve all\" / \"reject\""
            )
        if result.status == WorkflowStatus.COMPLETED:
            plan_text = result.steps[-2].result or result.to_report()
            return plan_text
        return (
            f"Could not finish preparing the environment "
            f"({result.stopped_reason or result.status.value}):\n\n{result.to_report()}"
        )

    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Building a plan...")
    try:
        dispatched_prompt = hackathon_assistant.dispatch(user_message)
        if dispatched_prompt or ("hackathon" in lower and any(w in lower for w in ("timeline", "task breakdown", "workstream", "tasks for"))):
            # Ideation timeline / task breakdown request — route via hackathon assistant
            history = get_history(session_id, limit=20)
            system_prompt = dispatched_prompt or hackathon_assistant.idea_generation_prompt()
            ctx_block = session_context.context_to_prompt_block(session_id)
            return await asyncio.to_thread(
                llm_orchestrator.run, system_prompt, user_message, history, ctx_block,
                num_predict=1500,
            )
        elif "hackathon" in lower:
            plan = task_planner.create_plan("hackathon_environment")
        elif "exam" in lower:
            # Phase 6 Feature 13 — routed through the workflow_engine's
            # real "exam_prep" workflow (actual LLM-backed revision
            # plan + practice-question generation, OBSERVE/PLAN/ACT/
            # VERIFY, progress/audit like every other Phase 6
            # workflow) instead of core/task_planner.py's old static
            # plan_exam_prep(), which only ever described steps
            # without doing them.
            subject = _extract_topic(user_message)
            wf = workflow_engine.create_workflow(
                "exam_prep",
                user_request=user_message,
                goal=f"Exam prep for {subject or 'the exam'}",
                session_id=session_id,
            )
            result = await workflow_engine.run(wf.id, broadcast=manager.broadcast)
            if result.status == WorkflowStatus.COMPLETED:
                return result.steps[-1].result or result.to_report()
            return (
                f"Could not finish preparing exam prep "
                f"({result.stopped_reason or result.status.value}):\n\n{result.to_report()}"
            )
        else:
            import re as _re
            if _re.match(r"^(?:(?:please\s+)?(?:make|create|build)\s+(?:me\s+)?a\s+plan|plan)$", lower.strip(" .?!")):
                return (
                    "Can put together a plan for a hackathon environment or exam prep so far. "
                    "Which did you have in mind?"
                )
            else:
                ctx = context_manager.gather(session_id=session_id)
                plan = task_planner.decompose_objective(
                    user_message,
                    context=ctx,
                    memory_context=memory_context,
                    session_id=session_id,
                )
    except ValueError as e:
        return say("err_generic", error=f"could not build plan: {e}")
    confirmation_note = (
        " I'll need your go-ahead before any step that touches files or the terminal."
        if plan.requires_confirmation else ""
    )
    return f"{plan.to_text()}\n\n(Proceed?{confirmation_note})"


async def handle_project_analysis(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.PROJECT_ANALYSIS."""
    # Phase 6 Feature 4 — routes through the central workflow
    # engine, not a one-shot tool call: this is a bounded,
    # multi-step, evidence-based review (structure -> entry
    # points -> dependencies -> static analysis -> git status
    # -> report), read-only by construction (see
    # workflows/project_review.py's module docstring for why
    # it needs no permission gate).
    ctx = context_manager.gather(session_id=session_id)
    project_path = ctx.active_project_path
    if not project_path:
        return (
            "No active project selected. Which "
            "project directory to review?"
        )
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Reviewing your project...")
    wf = workflow_engine.create_workflow(
        "project_review",
        user_request=user_message,
        goal=f"Project review for {project_path}",
        project_path=project_path,
        session_id=session_id,
    )
    result = await workflow_engine.run(wf.id, broadcast=manager.broadcast)
    if result.status == WorkflowStatus.COMPLETED:
        report = next((s.result for s in result.steps if s.description == "Generate project health report" and s.result), "")
        suggestions = result.steps[-1].result or ""
        return f"{report}\n\n{suggestions}".strip() or result.to_report()
    if result.status == WorkflowStatus.WAITING_FOR_PERMISSION:
        return "Need confirmation before continuing review."
    return (
        f"Could not finish reviewing project "
        f"({result.stopped_reason or result.status.value}). Here's what I found before stopping:\n\n"
        f"{result.to_report()}"
    )

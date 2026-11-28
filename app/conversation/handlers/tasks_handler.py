"""
app/conversation/handlers/tasks_handler.py - Handler for natural language task management.
"""

import time
from datetime import datetime, timezone
from typing import Optional, Any

from app.conversation.turn_context import TurnResult
from app.memory import save_message
from app.ws.manager import manager
from app.ai.persona import say

try:
    from app.projects import tasks, notifications
except ImportError:
    try:
        from automation import tasks, notifications
    except ImportError:
        import tasks, notifications


async def handle_tasks_turn(
    effective_message: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Check if message is a task command and handle it if so."""
    parsed_task = tasks.parse_task_command(effective_message)
    if not parsed_task:
        return None

    task_act = parsed_task.get("action")
    if task_act == "list":
        cur_tasks = tasks.list_tasks(limit=10)
        if not cur_tasks:
            task_msg = "No active tasks at the moment."
        else:
            t_lines = ["Logged tasks:"]
            for t in cur_tasks:
                st_icon = "[X]" if t.status == "completed" else "[-]"
                t_lines.append(f"{st_icon} **{t.title}** ({t.priority.capitalize()} priority, {t.progress}%)")
            task_msg = "\n".join(t_lines)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        save_message(session_id, "assistant", task_msg, metadata={"timings": timings, "trace_id": trace_id})
        await manager.broadcast({
            "type": "message", "role": "assistant", "content": task_msg,
            "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "timings": timings, "trace_id": trace_id,
        })
        return TurnResult(
            response=task_msg, session_id=session_id,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            timings=timings, trace_id=trace_id,
        )

    elif task_act == "create":
        new_t = tasks.create_task(
            title=parsed_task["title"],
            priority=parsed_task.get("priority", "medium"),
        )
        notif = notifications.create_notification(
            title="Task Created",
            message=f"Created task: {new_t.title}",
            notif_type="info",
            source="assistant",
        )
        await manager.broadcast({"type": "task_created", "task": new_t.to_dict()})
        await manager.broadcast({"type": "notification", "data": notif.to_dict()})
        task_msg = say("task_created", title=new_t.title)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        save_message(session_id, "assistant", task_msg, metadata={"timings": timings, "trace_id": trace_id})
        await manager.broadcast({
            "type": "message", "role": "assistant", "content": task_msg,
            "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "timings": timings, "trace_id": trace_id,
        })
        return TurnResult(
            response=task_msg, session_id=session_id,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            timings=timings, trace_id=trace_id,
        )

    elif task_act == "complete":
        tgt = parsed_task.get("target", "")
        all_t = tasks.list_tasks(limit=50)
        matched = next((t for t in all_t if t.id == tgt or tgt.lower() in t.title.lower()), None)
        if matched:
            upd_t = tasks.update_task(matched.id, status="completed", progress=100)
            notif = notifications.create_notification(
                title="Task Completed",
                message=f"Completed task: {upd_t.title}",
                notif_type="success",
                source="assistant",
            )
            await manager.broadcast({"type": "task_updated", "task": upd_t.to_dict()})
            await manager.broadcast({"type": "notification", "data": notif.to_dict()})
            task_msg = say("task_completed", title=upd_t.title)
        else:
            task_msg = f"Couldn't find a task matching '{tgt}'."
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        save_message(session_id, "assistant", task_msg, metadata={"timings": timings, "trace_id": trace_id})
        await manager.broadcast({
            "type": "message", "role": "assistant", "content": task_msg,
            "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            "timings": timings, "trace_id": trace_id,
        })
        return TurnResult(
            response=task_msg, session_id=session_id,
            timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            timings=timings, trace_id=trace_id,
        )

    return None

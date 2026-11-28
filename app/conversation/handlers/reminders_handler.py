"""
app/conversation/handlers/reminders_handler.py - Handler for Intent.REMINDER.
"""

import asyncio
import re
import time
from typing import Optional, Any
from app.conversation.intent_router import Intent
from app.ai.persona import say
import core.session_context as sc
try:
    from app.automation import reminders
except ImportError:
    import reminders
try:
    from app.conversation import context_engine
except ImportError:
    import context_engine


async def handle_reminders(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.REMINDER requests."""
    msg_lower = user_message.lower()

    # 1. Snooze (Phase 4 Task 3)
    snooze_match = re.search(r"\bsnooze(?:\s+for\s+(\d+)\s*(minutes?|mins?|hours?|hrs?))?\b", msg_lower)
    if snooze_match:
        mins = 10
        if snooze_match.group(1):
            val = int(snooze_match.group(1))
            unit = (snooze_match.group(2) or "min").lower()
            mins = val * 60 if "hour" in unit or "hr" in unit else val
        updated = await asyncio.to_thread(reminders.snooze_latest, mins)
        if updated:
            return f"Snoozed '{updated['text']}' for {mins} minutes."
        return f"Snoozed for {mins} minutes."

    # 2. Dismiss (Phase 4 Task 3)
    dismiss_match = re.search(r"\bdismiss(?:\s+(?:that|the\s+reminder|the\s+timer|it|all))?\b", msg_lower)
    if dismiss_match:
        dismissed = await asyncio.to_thread(reminders.dismiss_latest)
        if dismissed:
            return f"Dismissed: '{dismissed['text']}'."
        return "No active reminder or timer to dismiss."

    # 3. Cancel timer (Phase 4 Task 3)
    if re.search(r"\b(?:cancel|stop|delete|remove)\s+(?:the\s+)?timer\b", msg_lower):
        cancelled = await asyncio.to_thread(reminders.cancel_active_timer)
        if cancelled:
            return f"Cancelled timer for {cancelled['text']}."
        return "No active timer to cancel."

    # 4. Create timer (Phase 4 Task 3)
    timer_match = re.search(
        r"\b(?:set\s+(?:a\s+)?timer|create\s+(?:a\s+)?timer|timer\s+for)\s+(?:for\s+)?(\d+)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+(?:for|to|called|named)\s+(.+))?\b",
        msg_lower,
    )
    if timer_match:
        val = int(timer_match.group(1))
        unit = (timer_match.group(2) or "min").lower()
        dur_secs = val * 3600 if "hour" in unit or "hr" in unit else (val * 60 if "min" in unit else val)
        label = (timer_match.group(3) or "Timer").strip().capitalize()
        timer = await asyncio.to_thread(reminders.create_timer, dur_secs, label=label, session_id=session_id)
        dur_str = f"{val} {unit}"
        return f"Timer set for {dur_str}: {label}."

    # 5. List timers
    if re.search(r"\b(list|show|what|any)\b.{0,20}\btimers?\b", msg_lower):
        active_timers = await asyncio.to_thread(reminders.get_reminders, reminders.STATUS_PENDING, 50, "timer")
        if not active_timers:
            return "No active timers."
        lines = ["YOUR TIMERS", ""]
        for t in active_timers:
            lines.append(f"- {t['text']} — {reminders.format_due_local(t['due_at'])}")
        return "\n".join(lines)

    wants_list = bool(re.search(r"\b(what|which|list|any)\b.{0,20}\breminders?\b|\breminders?\b.{0,10}\bdo i have\b", msg_lower))
    wants_cancel = bool(re.search(r"\b(cancel|delete|remove)\b.{0,20}\breminders?\b", msg_lower))

    if wants_list:
        pending = await asyncio.to_thread(reminders.get_reminders, reminders.STATUS_PENDING, 50, "reminder")
        if not pending:
            return "No pending reminders."
        lines = ["YOUR REMINDERS", ""]
        for rem in pending:
            lines.append(f"- {rem['text']} — {reminders.format_due_local(rem['due_at'])}")
        return "\n".join(lines)

    if wants_cancel:
        # Match by content, not by an ID the user was never
        # shown — search text is whatever's left after
        # stripping the cancel/delete verb and "reminder(s)".
        search_text = re.sub(r"\b(cancel|delete|remove|my|the|about|reminders?)\b", "", user_message, flags=re.IGNORECASE).strip()
        matches = await asyncio.to_thread(reminders.find_pending_by_text, search_text) if search_text else []
        if not matches:
            pending = await asyncio.to_thread(reminders.get_reminders, reminders.STATUS_PENDING)
            if not pending:
                return "No pending reminders to cancel."
            lines = ["Unclear which one you mean. Your reminders:", ""]
            for rem in pending:
                lines.append(f"- {rem['text']} — {reminders.format_due_local(rem['due_at'])}")
            return "\n".join(lines)
        if len(matches) > 1:
            lines = ["More than one matches — which did you mean?", ""]
            for rem in matches:
                lines.append(f"- {rem['text']} — {reminders.format_due_local(rem['due_at'])}")
            return "\n".join(lines)
        cancelled = await asyncio.to_thread(reminders.cancel_reminder, matches[0]["id"])
        if not cancelled:
            return "Could not cancel that reminder — it may already be gone."
        return f"Cancelled: {matches[0]['text']}."

    # Otherwise: create (with multi-turn slot preservation — DEF-REM-01).
    due_at = reminders.parse_due_time(user_message)
    reminder_text = reminders.extract_reminder_text(user_message)

    if due_at is None and not reminder_text:
        return "What should I remind you about, and at what time?"

    if due_at is None:
        # Text known, due time missing — persist pending state and ask for time
        sc.set_pending_reminder(session_id, {
            "text": reminder_text,
            "waiting_for": "time",
            "created_at": time.time(),
        })
        return (
            "What time should I set that for? (For example, \"at 5pm\", "
            "\"tomorrow at 10am\", or \"in 2 hours\".)"
        )

    if not reminder_text:
        # Due time known, text missing — persist pending state and ask for text
        sc.set_pending_reminder(session_id, {
            "due_at": due_at.isoformat(),
            "waiting_for": "text",
            "created_at": time.time(),
        })
        return "What should I remind you about?"

    # Both slots known in a single turn:
    created = await asyncio.to_thread(reminders.create_reminder, session_id, reminder_text, due_at)
    context_engine.context_engine.record_action(session_id, f"Created a reminder: {reminder_text}")
    return say("reminder_created", text=reminder_text, when=reminders.format_due_local(created['due_at']))

"""
app/ai/responses.py - JARVIS Response Catalogue & Variant Selector.
Provides say(key, session_id=None, tone=None, **ctx) -> str.
Single source of truth for all canned and parameterized assistant utterances.
Zero honorifics or corporate filler.
"""

import os
import sys
import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.responses")

# In-memory tracking of the last returned variant index: (session_id or "_global_", key) -> int
_last_used_indices: Dict[Tuple[str, str], int] = {}

# Keys starting with these prefixes MUST have strictly neutral, objective tone
NEUTRAL_PREFIXES = ("err_", "warn_", "confirm_", "security_")

CATALOGUE: Dict[str, List[str]] = {
    # ── Short confirmations (<= 5 words) ──
    "done": [
        "Done.",
        "All set.",
        "On it — done.",
    ],
    "opened": [
        "Opened.",
        "Done — opened {target}.",
        "Running {target}.",
    ],
    "closed": [
        "Closed {target}.",
        "Done — closed {target}.",
    ],
    "cancelled_all": [
        "Cancelled. Everything pending is cleared.",
        "Cancelled. Stopped and cleared.",
    ],
    "cancelled_nothing": [
        "Nothing was running.",
    ],
    "paused": [
        "Paused.",
        "On hold.",
    ],
    "resumed": [
        "Resumed.",
        "Back on track.",
    ],
    "approved": [
        "Approved.",
        "Action approved.",
    ],
    "approved_n": [
        "Approved {count} actions.",
        "Approved {count} tasks.",
    ],
    "rejected": [
        "Rejected.",
        "Action rejected.",
    ],
    "approved_all": [
        "Approved all pending actions.",
        "Everything approved.",
    ],
    "action_cancelled": [
        "Standing down.",
    ],
    "pleasantry_thanks": [
        "Anytime.",
    ],
    "pleasantry_bye": [
        "Standing by.",
    ],

    # ── Memory & Context ──
    "remembered": [
        "Remembered: {fact}",
        "Noted — {fact}",
        "Got it: {fact}",
        "Filed away: {fact}",
    ],
    "memory_updated": [
        "Updated that.",
        "Memory updated.",
    ],
    "memory_cleared": [
        "Memory cleared.",
        "All wiped clean.",
    ],
    "project_status_updated": [
        "Project status updated.",
        "Updated project status.",
    ],

    # ── Reminders & Timers ──
    "reminder_created": [
        "Reminder set — {text}, {when}.",
        "I'll nudge you to {text} {when}.",
    ],
    "reminder_time_unclear": [
        "What time should I set that for? (e.g., 'at 5pm', 'in 2 hours')",
        "Give me a time for that — like 'at 6pm' or 'in 30 minutes'.",
    ],
    "reminder_list": [
        "Active reminders:\n{reminders}",
    ],
    "reminder_none": [
        "No active reminders right now.",
        "You have no reminders set.",
    ],
    "reminder_deleted": [
        "Reminder removed.",
        "Deleted that reminder.",
    ],

    # ── Tool States & System Control ──
    "nothing_running": [
        "Nothing is running right now.",
        "No active tasks running.",
    ],
    "nothing_waiting_approval": [
        "Nothing is waiting for approval.",
        "No pending actions to approve.",
    ],
    "no_active_project": [
        "You don't have an active project selected.",
        "No active project selected.",
        "You haven't set an active project yet.",
    ],
    "monitoring_on": [
        "System monitoring active.",
        "Monitoring turned on.",
    ],
    "monitoring_off": [
        "Monitoring stopped.",
        "System monitoring disabled.",
        "Monitoring turned off.",
    ],
    "time_is": [
        "It is currently {time}.",
        "It is {time}.",
        "Currently {time}.",
    ],
    "date_is": [
        "Today is {date}.",
        "It's {date}.",
    ],
    "screenshot_taken": [
        "Screenshot captured: {path}",
        "Saved screenshot to {path}",
    ],
    "clipboard_copied": [
        "Copied to clipboard.",
        "Done — copied.",
    ],
    "system_status": [
        "CPU: {cpu}% | RAM: {ram_used_gb:.1f}/{ram_total_gb:.1f} GB ({ram_percent}%)",
    ],
    "app_launched": [
        "Launched {app_name}.",
        "Opened {app_name}.",
    ],
    "app_launch_failed": [
        "Couldn't launch {app_name}: {error}",
        "Failed to open {app_name}: {error}",
    ],
    "command_executed": [
        "Command finished with exit code {code}.",
        "Executed: exit code {code}.",
    ],
    "note_created": [
        "Note saved: {title}",
        "Saved note: {title}",
    ],
    "task_created": [
        "Task created: {title}",
        "Added task: {title}",
    ],
    "task_completed": [
        "Task completed: {title}",
        "Marked {title} done.",
    ],
    "audit_cleared": [
        "Audit logs cleared.",
        "Logs cleared.",
    ],
    "agent_restarting": [
        "Restarting voice agent...",
    ],
    "agent_restarted": [
        "Agent restarted.",
    ],
    "agent_stopped": [
        "Agent stopped.",
    ],
    "agent_started": [
        "Agent started.",
    ],
    "research_started": [
        "Started research on {topic}.",
        "Digging into {topic}.",
    ],

    # ── Tool Integration Keys ──
    "tools_perm_unreachable": [
        "Could not reach permission system to run {tool_name}: {error}",
    ],
    "tools_perm_confirm_needed": [
        "Confirmation needed before running {tool_name} — check the screen.",
    ],
    "tools_perm_blocked": [
        "Not able to run '{tool_name}'.",
    ],
    "tools_perm_error": [
        "Failed to run that: {message}",
    ],
    "tools_search_web_failed": [
        "Unable to retrieve search results for '{query}' due to network connectivity.",
    ],
    "tools_launch_invalid_path": [
        "Didn't open {app_name} — the provided path contains invalid characters.",
    ],
    "tools_launch_path_not_found": [
        "Didn't open {app_name} — '{path}' doesn't exist on this system.",
    ],
    "tools_launch_already_running": [
        "{app_name} is already open{where}.",
    ],
    "tools_launch_failed": [
        "Failed to open {app_name}: {error}",
    ],
    "tools_launch_opened": [
        "Opened {app_name}{where} ({process}).",
    ],
    "tools_launch_unconfirmed": [
        "Sent launch request for {app_name}{where}, but couldn't confirm it started: {reason}",
    ],
    "tools_launch_not_started": [
        "Tried to open {app_name}{where}, but it didn't start: {reason}",
    ],
    "tools_close_which": [
        "Which application should I close?",
    ],
    "tools_close_critical": [
        "Cannot close {app_name} because it is a critical system process.",
    ],
    "tools_close_proc_err": [
        "Could not inspect processes to close '{app_name}': {error}",
    ],
    "tools_close_not_running": [
        "{app_name} is not currently running.",
    ],
    "tools_close_failed": [
        "Attempted to close {app_name}, but the process could not be terminated.",
    ],
    "tools_close_done": [
        "Closed {app_name}.",
    ],
    "tools_url_disallowed": [
        "Disallowed URL scheme for '{site_name}'. Only http and https URLs can be opened.",
    ],
    "tools_email_invalid": [
        "Email request lacks valid recipient, subject, or message content.",
    ],

    # ── System Health & Storage Keys ──
    "health_security_unreachable": [
        "Could not reach Windows Security: {reason}",
    ],
    "health_storage_unreachable": [
        "Could not read storage information: {reason}",
    ],
    "health_storage_analysis_failed": [
        "Could not analyze storage: {reason}",
    ],
    "health_storage_no_junk": [
        "No junk-file locations found on this system.",
    ],
    "health_large_files_failed": [
        "Could not search for large files: {reason}",
    ],
    "health_large_files_none": [
        "Didn't find anything unusually large under {root}.",
    ],
    "health_cleanup_preview_failed": [
        "Could not prepare cleanup preview: {reason}",
    ],
    "health_cleanup_nothing_safe": [
        "Nothing in the SAFE_TO_CLEAN categories to remove right now.",
    ],
    "health_cleanup_preview_found": [
        "Found {size} of potentially removable data.",
    ],
    "health_cleanup_failed": [
        "Could not complete cleanup: {reason}",
    ],
    "health_cleanup_done": [
        "Cleanup complete. Freed {size} across {count} files.",
    ],

    # ── Clarifications & Voice Interactivity ──
    "clarify_which_project": [
        "Which project do you mean?",
        "Tell me which project you're working on.",
    ],
    "clarify_repeat": [
        "Didn't catch that. Say again?",
        "I missed that — say that again?",
    ],
    "ws_connected": [
        "JARVIS interface connected.",
        "Connected and ready.",
    ],
    "voice_read_back": [
        "I heard: '{text}'. Do that?",
        "I heard: '{text}'. Should I proceed?",
    ],
    "voice_incomplete": [
        "I'm listening — please go on.",
        "Go ahead, I'm listening.",
    ],

    # ── Neutral Error & Warning Catalogue (Keys starting with err_ / warn_ / confirm_) ──
    "err_llm_unreachable": [
        "I can't reach Ollama — it doesn't look like it's running.",
        "Ollama is unreachable. Please verify that the local Ollama service is running.",
    ],
    "err_llm_trouble": [
        "I'm having trouble formulating a response right now. Please try rephrasing.",
    ],
    "err_circuits_busy": [
        "I ran into a temporary issue. Please try again in a moment.",
    ],
    "err_ollama_trouble": [
        "I couldn't reach Ollama — check if the local service is running.",
    ],
    "err_model_missing": [
        "The model {model} is not installed or available in Ollama.",
    ],
    "err_timeout": [
        "The request took too long and timed out.",
    ],
    "err_generic": [
        "Operation failed: {error}",
    ],
    "err_image_failed": [
        "Could not process that image: {error}",
    ],
    "err_document_failed": [
        "Could not read that document: {error}",
    ],
    "warn_destructive_confirm": [
        "This will permanently {action}. Confirm to proceed.",
        "Warning: {action} cannot be undone. Do you want to proceed?",
    ],
    "confirm_clear_logs": [
        "Confirm clearing all audit logs?",
    ],
}


def say(key: str, session_id: Optional[str] = None, tone: Optional[str] = None, **ctx) -> str:
    """
    Retrieve and format a response from the catalogue.
    Variants rotate per session so the same variant is never repeated twice in a row.
    """
    variants = CATALOGUE.get(key)

    if variants is None:
        # In test environments, fail loudly to catch missing catalogue keys early
        if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
            raise KeyError(f"Unknown response catalogue key: '{key}'")
        logger.warning(f"Unknown response catalogue key: '{key}'")
        return key

    # Handle single or multi-variant rotation
    sess_key = session_id or "_global_"
    last_idx = _last_used_indices.get((sess_key, key), -1)

    if len(variants) == 1:
        chosen_idx = 0
    else:
        # Pick the next index that differs from last_idx
        chosen_idx = (last_idx + 1) % len(variants)

    _last_used_indices[(sess_key, key)] = chosen_idx
    template = variants[chosen_idx]

    # Format the template with ctx arguments
    try:
        return template.format(**ctx)
    except KeyError as e:
        if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
            raise KeyError(f"Missing context variable {e} for catalogue key '{key}'")
        logger.warning(f"Missing context variable {e} for template '{template}'")
        return template


def format_action_confirmation(
    action: str,
    target: str = "",
    tool_result: Optional[Dict[str, Any]] = None,
    session_id: Optional[str] = None,
) -> str:
    """
    Format a verified short action confirmation utterance.
    CRITICAL POLICY: Never return 'Done.' or affirmative confirmation unless
    tool_result explicitly verifies successful execution.
    """
    if tool_result is None:
        raise ValueError(f"Cannot confirm action '{action}': verified tool execution result is required.")

    status = tool_result.get("status")
    if status == "pending_confirmation":
        return tool_result.get("message") or f"Confirmation needed before {action}ing {target}."
    if status == "blocked":
        return f"Cannot {action} that: {tool_result.get('message') or 'Action blocked by policy.'}"
    if status not in ("ok", "success") or tool_result.get("available") is False or tool_result.get("error"):
        err = tool_result.get("message") or tool_result.get("error") or tool_result.get("reason") or "action failed"
        return f"Could not {action} {target}: {err}".strip()

    # Tool verified as succeeded: return concise confirmation
    return say("done", session_id=session_id)


"""
app/conversation/meta_commands.py - Registry for exact-phrase meta-commands.

Part of Block B refactoring: extracts deterministic meta-commands
(workflow control, approval, project health, audit log, suggestions)
out of run_turn into a structured, priority-ordered registry.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional, Any, Awaitable, List
import pytz

from app.conversation.turn_context import TurnResult
from app.conversation.deps import Deps, get_default_deps
from app.ai.persona import say
from app.memory import save_message, get_recent_events
from app.conversation.turn_helpers import _format_activity_event
from app.tools.permissions import permission_manager
from app.automation.workflow_engine import workflow_engine, WorkflowStatus, is_active as _workflow_is_active
try:
    from app.projects.project_health import project_health_monitor
except ImportError:
    from project_health import project_health_monitor
from app.ws.manager import manager
from app.conversation.context_manager import context_manager
import core.session_context as sc


@dataclass
class MetaCommandContext:
    lower_message: str
    session_id: str
    exec_path: Any
    timings: dict
    trace_id: str
    deps: Optional[Deps] = None


@dataclass
class MetaCommand:
    name: str
    priority: int
    matches: Callable[[str], bool]
    handler: Callable[[MetaCommandContext], Awaitable[TurnResult]]
    description: str = ""


# ── Matchers ──────────────────────────────────────────────────────────

_WORKFLOW_CONTROL_PHRASES = {
    "pause": ("pause", "pause it", "pause that", "pause the workflow",
              "pause the investigation", "pause the review"),
    "resume": ("continue", "resume", "keep going", "resume the workflow",
               "continue the investigation", "resume it"),
    "cancel": ("cancel", "cancel it", "cancel that", "stop", "cancel the workflow",
               "cancel the investigation", "cancel the review", "halt", "never mind",
               "stand down", "abort", "shut up", "be quiet"),
}
_ALL_WORKFLOW_PHRASES = (
    _WORKFLOW_CONTROL_PHRASES["pause"]
    + _WORKFLOW_CONTROL_PHRASES["resume"]
    + _WORKFLOW_CONTROL_PHRASES["cancel"]
)

_TIME_QUERIES = (
    "what time is it", "what is the time", "what's the time", "tell me the time",
    "current time", "time now", "what day is it", "what is today's date",
    "what's today's date", "what is the date", "what date is it", "today's date", "today date",
)
_TIME_REGEX = re.compile(r'^(?:what\s+is\s+|what\'s\s+)?(?:the\s+)?(?:current\s+)?time(?:\s+is\s+it)?$')

_APPROVE_N_REGEX = re.compile(r"^approve(?:\s+(\d+(?:\s*,\s*\d+)*))?$")
_APPROVAL_PHRASES = ("approve all", "approve everything", "reject", "reject it", "reject that", "deny")

_HEALTH_ENABLE_PHRASES = ("monitor this project", "start monitoring this project", "start monitoring")
_HEALTH_DISABLE_PHRASES = ("stop monitoring", "stop monitoring this project")
_HEALTH_REPORT_PHRASES = ("project health", "check project health", "how's my project", "hows my project", "health check")
_HEALTH_AUTO_START_PHRASES = (
    "start automatic health monitoring", "enable automatic health monitoring",
    "turn on automatic monitoring", "start automatic monitoring",
)
_HEALTH_AUTO_STOP_PHRASES = (
    "stop automatic health monitoring", "disable automatic health monitoring",
    "turn off automatic monitoring", "stop automatic monitoring",
)
_HEALTH_INTERVAL_REGEX = re.compile(r"^set health check interval to (\d+)\s*(minute|minutes|min|second|seconds|sec)?$")

_RECENT_ACTIVITY_REGEX_1 = re.compile(r"^(?:show |get )?recent(?: workflow)?(?: activity)?(?: (\d+))?$")
_RECENT_ACTIVITY_REGEX_2 = re.compile(r"^(?:show )?(?:the )?audit log(?: (\d+))?$")

_AUDIT_CLEAR_PROMPT_PHRASES = (
    "clear logs", "clear the logs", "clear audit log", "clear the audit log",
    "clear activity log", "clear the activity log",
)
_AUDIT_CONFIRM_CLEAR_PHRASES = (
    "confirm clear logs", "confirm clear audit log", "yes clear logs", "yes, clear logs",
)

_SUGGESTIONS_SHOW_PHRASES = (
    "suggestions", "any suggestions", "any suggestions?", "what do you suggest",
    "what do you suggest?", "show suggestions",
)
_SUGGESTIONS_DISMISS_PHRASES = ("dismiss suggestions", "dismiss all suggestions", "clear suggestions")


def match_workflow_control(msg: str) -> bool:
    return msg in _ALL_WORKFLOW_PHRASES


def match_time_date(msg: str) -> bool:
    return msg in _TIME_QUERIES or bool(_TIME_REGEX.match(msg))


def match_workflow_approval(msg: str) -> bool:
    return bool(_APPROVE_N_REGEX.match(msg)) or msg in _APPROVAL_PHRASES


def match_project_health_enable(msg: str) -> bool:
    return msg in _HEALTH_ENABLE_PHRASES


def match_project_health_disable(msg: str) -> bool:
    return msg in _HEALTH_DISABLE_PHRASES


def match_project_health_report(msg: str) -> bool:
    return msg in _HEALTH_REPORT_PHRASES


def match_project_health_auto_start(msg: str) -> bool:
    return msg in _HEALTH_AUTO_START_PHRASES


def match_project_health_auto_stop(msg: str) -> bool:
    return msg in _HEALTH_AUTO_STOP_PHRASES


def match_project_health_set_interval(msg: str) -> bool:
    return bool(_HEALTH_INTERVAL_REGEX.match(msg))


def match_audit_log_recent(msg: str) -> bool:
    if msg in ("recent", "recently"):
        return False
    return bool(_RECENT_ACTIVITY_REGEX_1.match(msg) or _RECENT_ACTIVITY_REGEX_2.match(msg))


def match_audit_log_clear_prompt(msg: str) -> bool:
    return msg in _AUDIT_CLEAR_PROMPT_PHRASES


def match_audit_log_confirm_clear(msg: str) -> bool:
    return msg in _AUDIT_CONFIRM_CLEAR_PHRASES


def match_suggestions_show(msg: str) -> bool:
    return msg in _SUGGESTIONS_SHOW_PHRASES


def match_suggestions_dismiss(msg: str) -> bool:
    return msg in _SUGGESTIONS_DISMISS_PHRASES


# ── Handlers ─────────────────────────────────────────────────────────

async def handle_workflow_control(ctx: MetaCommandContext) -> TurnResult:
    _lower = ctx.lower_message
    active = workflow_engine.latest_for_session(ctx.session_id)
    if _lower in _WORKFLOW_CONTROL_PHRASES["cancel"]:
        had_active = bool(active and _workflow_is_active(active.status))
        if had_active:
            workflow_engine.cancel(active.id)
        cleared_pending = permission_manager.clear_all_pending()
        sc.clear_pending_reminder(ctx.session_id)
        if had_active or cleared_pending > 0:
            reply = say("cancelled_all")
        else:
            reply = say("cancelled_nothing")
    elif active is None or not _workflow_is_active(active.status):
        reply = say("cancelled_nothing")
    elif _lower in _WORKFLOW_CONTROL_PHRASES["pause"]:
        workflow_engine.pause(active.id)
        reply = say("paused")
    else:  # resume
        if active.status != WorkflowStatus.PAUSED:
            reply = "That workflow isn't paused."
        else:
            workflow_engine.resume(active.id, broadcast=manager.broadcast)
            reply = say("resumed")
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(
        response=reply, session_id=ctx.session_id,
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        intent="WORKFLOW_CONTROL",
        execution_path=ctx.exec_path,
        timings=ctx.timings,
        trace_id=ctx.trace_id,
    )


async def handle_time_date(ctx: MetaCommandContext) -> TurnResult:
    _lower = ctx.lower_message
    ist = pytz.timezone("Asia/Kolkata")
    now = datetime.now(ist)
    time_str = now.strftime("%I:%M %p").lstrip("0")
    date_str = now.strftime("%A, %B %d, %Y")
    if any(w in _lower for w in ("date", "day")):
        reply = say("date_is", session_id=ctx.session_id, date=date_str)
    else:
        reply = say("time_is", session_id=ctx.session_id, time=time_str)
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(
        response=reply, session_id=ctx.session_id,
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        intent="GENERAL_CHAT",
        execution_path=ctx.exec_path,
        timings=ctx.timings,
        trace_id=ctx.trace_id,
    )


async def handle_workflow_approval(ctx: MetaCommandContext) -> TurnResult:
    _lower = ctx.lower_message
    _approve_n_match = _APPROVE_N_REGEX.match(_lower)
    active = workflow_engine.latest_for_session(ctx.session_id)
    if active is None or active.status != WorkflowStatus.WAITING_FOR_PERMISSION:
        reply = say("nothing_waiting_approval")
    elif _lower in ("reject", "reject it", "reject that", "deny"):
        workflow_engine.reject_next_step(active.id, broadcast=manager.broadcast)
        reply = say("rejected")
    elif _lower in ("approve all", "approve everything"):
        workflow_engine.approve_all_remaining(active.id, broadcast=manager.broadcast)
        reply = say("approved_all")
    else:
        indices_raw = _approve_n_match.group(1) if _approve_n_match else None
        count = len(indices_raw.split(",")) if indices_raw else 1
        workflow_engine.approve_steps(active.id, count=count, broadcast=manager.broadcast)
        reply = say("approved_n", count=count) if count > 1 else say("approved")
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(
        response=reply, session_id=ctx.session_id,
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        intent="WORKFLOW_APPROVAL",
        execution_path=ctx.exec_path,
        timings=ctx.timings,
        trace_id=ctx.trace_id,
    )


async def handle_project_health_enable(ctx: MetaCommandContext) -> TurnResult:
    active_deps = ctx.deps or get_default_deps()
    cm = active_deps.get_context_manager()
    c = cm.gather(session_id=ctx.session_id)
    if not c.active_project_path:
        reply = say("no_active_project")
    else:
        project_health_monitor.enable(c.active_project_path)
        reply = f"Monitoring {c.active_project_path}. Ask me for a health check any time."
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_project_health_disable(ctx: MetaCommandContext) -> TurnResult:
    active_deps = ctx.deps or get_default_deps()
    cm = active_deps.get_context_manager()
    c = cm.gather(session_id=ctx.session_id)
    if c.active_project_path and project_health_monitor.is_enabled(c.active_project_path):
        project_health_monitor.disable(c.active_project_path)
        reply = say("monitoring_off")
    else:
        reply = "I wasn't monitoring that project."
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_project_health_report(ctx: MetaCommandContext) -> TurnResult:
    active_deps = ctx.deps or get_default_deps()
    cm = active_deps.get_context_manager()
    c = cm.gather(session_id=ctx.session_id)
    if not c.active_project_path:
        reply = say("no_active_project")
    elif not project_health_monitor.is_enabled(c.active_project_path):
        reply = (
            "Not monitoring that project yet \u2014 say \"monitor this project\" "
            "and I'll start tracking it."
        )
    else:
        report = await project_health_monitor.get_report(c.active_project_path)
        reply = report.to_text()
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_project_health_auto_start(ctx: MetaCommandContext) -> TurnResult:
    project_health_monitor.set_broadcast_fn(manager.broadcast)
    started = project_health_monitor.start_auto_monitor()
    reply = (
        f"Automatic health monitoring is running \u2014 checking every "
        f"{int(project_health_monitor.auto_interval_seconds // 60)} minute(s)."
        if started else
        "Automatic health monitoring is already running."
    )
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_project_health_auto_stop(ctx: MetaCommandContext) -> TurnResult:
    was_running = project_health_monitor.is_auto_monitor_running()
    project_health_monitor.stop_auto_monitor()
    reply = say("monitoring_off") if was_running else "Automatic health monitoring was not running."
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_project_health_set_interval(ctx: MetaCommandContext) -> TurnResult:
    _interval_match = _HEALTH_INTERVAL_REGEX.match(ctx.lower_message)
    if _interval_match:
        value = int(_interval_match.group(1))
        unit = _interval_match.group(2) or "minutes"
        seconds = value if unit.startswith("sec") else value * 60
        applied = project_health_monitor.set_auto_interval(seconds)
        reply = f"Health check interval set to {int(applied // 60)} minute(s)."
    else:
        reply = "Invalid interval format."
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_audit_log_recent(ctx: MetaCommandContext) -> TurnResult:
    _lower = ctx.lower_message
    _recent_activity_match = (
        _RECENT_ACTIVITY_REGEX_1.match(_lower) or _RECENT_ACTIVITY_REGEX_2.match(_lower)
    )
    limit_raw = _recent_activity_match.group(1) if _recent_activity_match else None
    limit = max(1, min(int(limit_raw), 50)) if limit_raw else 10
    events = get_recent_events(limit=limit, event_type_prefix="workflow:")
    if not events:
        reply = "No recent workflow activity recorded."
    else:
        lines = [f"RECENT ACTIVITY (last {len(events)}):", ""]
        for e in events:
            lines.append(_format_activity_event(e))
        reply = "\n".join(lines)
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_audit_log_clear_prompt(ctx: MetaCommandContext) -> TurnResult:
    reply = 'This will permanently delete the workflow audit log. Say "confirm clear logs" to proceed.'
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_audit_log_confirm_clear(ctx: MetaCommandContext) -> TurnResult:
    active_deps = ctx.deps or get_default_deps()
    _clear = active_deps.get_clear_events()
    try:
        count = _clear()
        reply = say("audit_cleared") if count else "The audit log was already empty."
    except Exception as e:
        reply = f"Couldn't clear audit log: {e}"
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_suggestions_show(ctx: MetaCommandContext) -> TurnResult:
    active_deps = ctx.deps or get_default_deps()
    _cm = active_deps.get_context_manager()
    _se = active_deps.get_suggestion_engine()
    c = _cm.gather(session_id=ctx.session_id)
    if not c.active_project_path:
        reply = say("no_active_project")
    else:
        pending = _se.get_pending(c.active_project_path)
        if not pending:
            reply = "No suggestions right now."
        else:
            lines = ["SUGGESTIONS", ""] + [f"- {s.text}" for s in pending]
            reply = "\n".join(lines)
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


async def handle_suggestions_dismiss(ctx: MetaCommandContext) -> TurnResult:
    active_deps = ctx.deps or get_default_deps()
    _cm = active_deps.get_context_manager()
    _se = active_deps.get_suggestion_engine()
    c = _cm.gather(session_id=ctx.session_id)
    if not c.active_project_path:
        reply = say("no_active_project")
    else:
        count = _se.dismiss_all(c.active_project_path)
        reply = f"Dismissed {count} suggestion(s)." if count else "There were no pending suggestions."
    save_message(ctx.session_id, "assistant", reply)
    return TurnResult(response=reply, session_id=ctx.session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())


# ── Registry Definition ───────────────────────────────────────────────

META_COMMANDS: List[MetaCommand] = [
    MetaCommand("workflow_control", 10, match_workflow_control, handle_workflow_control, "Workflow pause/resume/cancel"),
    MetaCommand("time_date", 20, match_time_date, handle_time_date, "Time and date queries"),
    MetaCommand("workflow_approval", 30, match_workflow_approval, handle_workflow_approval, "Workflow approvals and rejections"),
    MetaCommand("project_health_enable", 40, match_project_health_enable, handle_project_health_enable, "Opt into project health monitoring"),
    MetaCommand("project_health_disable", 41, match_project_health_disable, handle_project_health_disable, "Opt out of project health monitoring"),
    MetaCommand("project_health_report", 42, match_project_health_report, handle_project_health_report, "On-demand project health report"),
    MetaCommand("project_health_auto_start", 43, match_project_health_auto_start, handle_project_health_auto_start, "Start background auto health monitoring"),
    MetaCommand("project_health_auto_stop", 44, match_project_health_auto_stop, handle_project_health_auto_stop, "Stop background auto health monitoring"),
    MetaCommand("project_health_set_interval", 45, match_project_health_set_interval, handle_project_health_set_interval, "Set health check interval"),
    MetaCommand("audit_log_recent", 50, match_audit_log_recent, handle_audit_log_recent, "View recent audit log activity"),
    MetaCommand("audit_log_clear_prompt", 51, match_audit_log_clear_prompt, handle_audit_log_clear_prompt, "Prompt confirmation for audit log clear"),
    MetaCommand("audit_log_confirm_clear", 52, match_audit_log_confirm_clear, handle_audit_log_confirm_clear, "Confirm audit log clear"),
    MetaCommand("suggestions_show", 60, match_suggestions_show, handle_suggestions_show, "Show pending proactive suggestions"),
    MetaCommand("suggestions_dismiss", 61, match_suggestions_dismiss, handle_suggestions_dismiss, "Dismiss proactive suggestions"),
]

# Ensure strict priority sorting
META_COMMANDS.sort(key=lambda c: c.priority)


async def dispatch_meta_command(
    lower_message: str,
    session_id: str,
    exec_path: Any,
    timings: dict,
    trace_id: str,
    deps: Optional[Deps] = None,
) -> Optional[TurnResult]:
    """Iterate through META_COMMANDS in priority order and execute the first match."""
    for cmd in META_COMMANDS:
        if cmd.matches(lower_message):
            ctx = MetaCommandContext(
                lower_message=lower_message,
                session_id=session_id,
                exec_path=exec_path,
                timings=timings,
                trace_id=trace_id,
                deps=deps,
            )
            return await cmd.handler(ctx)
    return None

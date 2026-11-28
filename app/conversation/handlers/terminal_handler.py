"""
app/conversation/handlers/terminal_handler.py - Handler for Intent.TERMINAL.
"""

from typing import Optional, Any
from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
import app.tools.terminal_tools as terminal_tools
try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry
try:
    from app.conversation import context_engine
except ImportError:
    import context_engine


def _format_successful_terminal_output(res: dict, session_id: str) -> str:
    """Format successful command output and record context/errors."""
    context_engine.context_engine.record_action(session_id, f"Ran command: {res['command']}")
    lines = [f"COMMAND\n{res['command']}", f"\nEXIT CODE\n{res.get('exit_code', 0)}"]
    if res.get("stdout", "").strip():
        lines.append(f"\nOUTPUT\n{res['stdout'].strip()}")
    if res.get("stderr", "").strip():
        lines.append(f"\nDIAGNOSTICS\n{res['stderr'].strip()}")
    extracted = res.get("extracted_error")
    if extracted and extracted.get("primary_error"):
        context_engine.context_engine.record_error(
            session_id, extracted.get("likely_root_cause") or extracted["primary_error"], source="terminal",
        )
        lines.append(f"\nLIKELY CAUSE\n{extracted.get('likely_root_cause') or extracted['primary_error']}")
    return "\n".join(lines)


def _format_failed_terminal_output(outcome: dict, command: str, session_id: str) -> str:
    """Format failed command execution diagnostics."""
    res = outcome.get("result")
    err_code = outcome.get("exit_code") or (res.get("exit_code") if isinstance(res, dict) else None) or 1
    lines = [f"COMMAND FAILED (exit code {err_code})\n{res.get('command', command) if isinstance(res, dict) else command}"]
    if isinstance(res, dict):
        if res.get("stdout", "").strip():
            lines.append(f"\nOUTPUT\n{res['stdout'].strip()}")
        if res.get("stderr", "").strip():
            lines.append(f"\nERROR\n{res['stderr'].strip()}")
        extracted = res.get("extracted_error")
        if extracted and extracted.get("primary_error"):
            context_engine.context_engine.record_error(
                session_id, extracted.get("likely_root_cause") or extracted["primary_error"], source="terminal",
            )
            lines.append(f"\nLIKELY CAUSE\n{extracted.get('likely_root_cause') or extracted['primary_error']}")
    else:
        lines.append(f"\nERROR\n{outcome.get('message', 'Command failed')}")
    return "\n".join(lines)


def _format_terminal_outcome(outcome: dict, command: str, session_id: str) -> str:
    """Route outcome to proper formatter according to status."""
    status = outcome.get("status")
    if status == "ok":
        return _format_successful_terminal_output(outcome["result"], session_id)
    elif status == "pending_confirmation":
        return f"Command requires confirmation: {outcome.get('message')}"
    elif status == "blocked":
        return f"Cannot run that: {outcome.get('message')}"
    return _format_failed_terminal_output(outcome, command, session_id)


async def handle_terminal(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.TERMINAL commands."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Preparing command...")
    command = terminal_tools.extract_command_from_message(user_message)
    if not command:
        return (
            "Ready to run that — provide the exact command: "
            "e.g. \"run `pytest -k foo`\"?"
        )
    outcome = await tool_registry.run_tool(
        "run_terminal_command", {"command": command}, broadcast=manager.broadcast,
    )
    return _format_terminal_outcome(outcome, command, session_id)

"""
app/conversation/handlers/file_handler.py - Handler for Intent.FILE_OPERATION.
"""

import os
import sys
from typing import Optional, Any
from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.conversation.context_manager import context_manager

_WINDOWS = sys.platform == "win32"

try:
    from app.core import debug_mode as debug_mode_module
except ImportError:
    import debug_mode as debug_mode_module

try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry


async def handle_file_operation(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.FILE_OPERATION."""
    ctx = context_manager.gather(session_id=session_id)
    msg_lower = user_message.lower()
    if any(k in msg_lower for k in ("project folder", "project directory", "open my project", "open project folder", "open a project folder", "workspace folder")):
        proj_root = ctx.active_project_path or os.getcwd()
        if _WINDOWS:
            import subprocess
            try:
                os.startfile(proj_root)
            except Exception:
                from app.tools.terminal_tools import get_sanitized_subprocess_env
                subprocess.Popen(["explorer", proj_root], env=get_sanitized_subprocess_env())
        return f"Opened project folder: `{proj_root}`."

    target_file = debug_mode_module.guess_target_file(user_message, ctx)
    if not target_file:
        return "Which file should I open?"
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Reading file...")
    outcome = await tool_registry.run_tool("read_relevant_file", {"file_path": target_file}, broadcast=manager.broadcast)
    if outcome.get("status") != "ok":
        return f"Could not read file: {outcome.get('message')}"
    result = outcome["result"]
    return f"Here's `{os.path.basename(target_file)}` ({result['total_lines']} lines):\n```{result['language']}\n{result['content']}\n```"

"""
app/conversation/handlers/screen_handler.py - Handler for Intent.SCREEN_ANALYSIS.
"""

import os
import re
from typing import Optional, Any
from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager

try:
    from app.conversation import context_engine
except ImportError:
    import context_engine

try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry


async def handle_screen_analysis(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.SCREEN_ANALYSIS."""
    _wants_saved_capture = bool(re.search(
        r"\b(take|save|capture|grab)\b.{0,20}\bscreenshot\b|\bscreenshot\b.{0,20}\b(save|keep)\b",
        user_message, re.IGNORECASE,
    ))
    _screen_tool = "capture_active_window" if _wants_saved_capture else "analyze_screen"

    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Preparing to look at your screen...")
    outcome = await tool_registry.run_tool(_screen_tool, {}, broadcast=manager.broadcast)
    status = outcome.get("status")
    if status == "pending_confirmation":
        return f"Need to inspect your screen: {outcome.get('message')}"
    elif status != "ok":
        return f"Could not inspect screen: {outcome.get('message')}"

    res = outcome["result"]
    if not res.get("available"):
        return f"Could not extract information from screen: {res.get('reason')}"

    if _wants_saved_capture:
        saved_path = res.get("screenshot_path")
        context_engine.context_engine.record_action(session_id, f"Saved a screenshot to {saved_path}")
        if not saved_path or not os.path.exists(saved_path):
            return "Captured screen, but the file was not saved."
        return f"Screenshot saved: {saved_path}"

    context_engine.context_engine.record_action(session_id, "Analyzed the screen")
    if res.get("detected_errors"):
        context_engine.context_engine.record_error(
            session_id, res["detected_errors"][0], source="screen",
            file=res["file_references"][0] if res.get("file_references") else None,
            line=res["line_references"][0] if res.get("line_references") else None,
        )

    current_context = context_engine.context_engine.gather(session_id)
    lines = [f"ACTIVE WINDOW\n{res.get('window_title') or 'unknown'} ({res.get('application_type') or 'UNKNOWN'})"]
    if current_context.project_name:
        lines.append(f"\nPROJECT\n{current_context.project_name}")
    if res.get("detected_errors"):
        lines.append("\nDETECTED ERRORS\n" + "\n".join(res["detected_errors"][:5]))
    if res.get("file_references"):
        lines.append("\nFILES REFERENCED\n" + ", ".join(res["file_references"]))
    if not res.get("detected_errors") and not res.get("file_references"):
        snippet = (res.get("extracted_text") or "").strip()[:500]
        lines.append(f"\nTEXT ON SCREEN (excerpt)\n{snippet or '(nothing recognizable was extracted)'}")
    return "\n".join(lines)

"""
app/conversation/handlers/system_handler.py - Handlers for system and app management intents:
- Intent.SYSTEM_SECURITY
- Intent.SYSTEM_STORAGE
- Intent.SYSTEM_MONITOR
- Intent.APP_LAUNCH
- Intent.APP_CLOSE
"""

import asyncio
import logging
import re
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.conversation.turn_helpers import _extract_app_name, _extract_close_app_name
from app.ai.responses import format_action_confirmation

try:
    from app.conversation import context_engine
except ImportError:
    import context_engine

try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry

try:
    from app.projects import system_health
except ImportError:
    import system_health

try:
    from app.memory import get_history
except ImportError:
    from memory import get_history

logger = logging.getLogger(__name__)


async def handle_system_security(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.SYSTEM_SECURITY."""
    msg_lower = user_message.lower()
    if "full" in msg_lower:
        scan_type = "full"
    elif any(w in msg_lower for w in ("scan", "virus", "threat", "safe", "malware")):
        scan_type = "quick"
    else:
        scan_type = None

    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="SYSTEM SECURITY SCAN — SCANNING...")
    scan_started = None
    if scan_type is not None:
        outcome = await tool_registry.run_tool("system_security_scan", {"scan_type": scan_type}, broadcast=manager.broadcast)
        status = outcome.get("status")
        if status == "pending_confirmation":
            return f"Security scan ready — {outcome.get('message')}"
        elif status not in ("ok",):
            return f"Could not start security scan: {outcome.get('message')}"
        scan_started = outcome["result"]

    context_engine.context_engine.record_action(
        session_id,
        f"Started a {scan_type} security scan" if scan_type else "Checked security status",
    )

    sec_status = await asyncio.to_thread(system_health.get_security_status)
    threats = await asyncio.to_thread(system_health.get_threat_detections)
    return system_health.format_security_report(sec_status, threats, scan_started)


async def handle_system_storage(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.SYSTEM_STORAGE."""
    msg_lower = user_message.lower()
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Reading storage information...")

    if any(w in msg_lower for w in ("clean", "cleanup", "remove junk", "delete junk")):
        analyze_outcome = await tool_registry.run_tool("system_storage_analyze", {}, broadcast=manager.broadcast)
        if analyze_outcome.get("status") != "ok":
            return f"Could not analyze storage: {analyze_outcome.get('message')}"
        analysis = analyze_outcome["result"]
        if not analysis.get("available"):
            return system_health.format_storage_analysis(analysis)

        safe_keys = [c["key"] for c in analysis.get("categories", []) if c["classification"] == "SAFE_TO_CLEAN" and c["size_bytes"] > 0]
        if not safe_keys:
            return "Nothing in SAFE_TO_CLEAN categories worth removing right now."

        clean_outcome = await tool_registry.run_tool(
            "system_clean_junk", {"category_keys": safe_keys, "dry_run": False}, broadcast=manager.broadcast,
        )
        if clean_outcome.get("status") == "pending_confirmation":
            preview = system_health.clean_junk(safe_keys, dry_run=True)
            return (
                f"{system_health.format_clean_preview(preview)}\n\n"
                f"Say confirm to remove these, or use the prompt above."
            )
        elif clean_outcome.get("status") == "ok":
            return system_health.format_clean_result(clean_outcome["result"])
        else:
            return f"Could not prepare cleanup: {clean_outcome.get('message')}"

    if any(w in msg_lower for w in ("large file", "biggest file", "taking up", "big files", "large files")):
        outcome = await tool_registry.run_tool("system_find_large_files", {}, broadcast=manager.broadcast)
        if outcome.get("status") != "ok":
            return f"Could not search for large files: {outcome.get('message')}"
        return system_health.format_large_files(outcome["result"])

    if any(w in msg_lower for w in ("free space", "how much storage", "disk space", "storage details")):
        outcome = await tool_registry.run_tool("system_storage_summary", {}, broadcast=manager.broadcast)
        if outcome.get("status") != "ok":
            return f"Could not read storage information: {outcome.get('message')}"
        return system_health.format_storage_summary(outcome["result"])

    outcome = await tool_registry.run_tool("system_storage_analyze", {}, broadcast=manager.broadcast)
    if outcome.get("status") != "ok":
        return f"Could not analyze storage: {outcome.get('message')}"
    return system_health.format_storage_analysis(outcome["result"])


async def handle_app_launch(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.APP_LAUNCH."""
    app_name = _extract_app_name(user_message)
    if not app_name and intent_result and getattr(intent_result, "raw", None):
        app_name = intent_result.raw.get("app_name")
    if not app_name:
        return "Which application should I open?"
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Opening {app_name}...")
    try:
        outcome = await tool_registry.run_tool(
            "open_application", {"app_name": app_name}, broadcast=manager.broadcast,
        )
        status = outcome.get("status")
        if status == "pending_confirmation":
            return outcome.get("message") or f"Confirmation needed before opening {app_name}."
        if status == "blocked":
            await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Blocked opening {app_name}")
            return f"Cannot open that: {outcome.get('message')}"
        if status != "ok":
            await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Failed opening {app_name}")
            return f"Could not open {app_name}: {outcome.get('message')}"
        context_engine.context_engine.record_action(session_id, f"Requested launch of {app_name}")
        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Completed: Opened {app_name}")
        return format_action_confirmation("open", target=app_name, tool_result=outcome, session_id=session_id)
    finally:
        await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)


async def handle_app_close(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.APP_CLOSE."""
    if intent_result and getattr(intent_result, "raw", None) and intent_result.raw.get("missing_target"):
        return "Which application should I close?"
    app_name = _extract_close_app_name(user_message)
    if not app_name:
        return "Which application should I close?"
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Closing {app_name}...")
    try:
        outcome = await tool_registry.run_tool(
            "close_application", {"app_name": app_name}, broadcast=manager.broadcast,
        )
        status = outcome.get("status")
        if status == "pending_confirmation":
            return outcome.get("message") or f"Confirmation needed before closing {app_name}."
        if status == "blocked":
            await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Blocked closing {app_name}")
            return f"Cannot close that: {outcome.get('message')}"
        if status != "ok":
            await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Failed closing {app_name}")
            return f"Could not close {app_name}: {outcome.get('message')}"
        context_engine.context_engine.record_action(session_id, f"Requested close of {app_name}")
        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Completed: Closed {app_name}")
        return format_action_confirmation("close", target=app_name, tool_result=outcome, session_id=session_id)
    finally:
        await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)


async def handle_system_monitor(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.SYSTEM_MONITOR."""
    msg_lower = user_message.lower()

    if "ollama" in msg_lower:
        import urllib.request
        is_running = False
        try:
            with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.0) as resp:
                if resp.status == 200:
                    is_running = True
        except Exception:
            pass
        if not is_running:
            import psutil
            is_running = any("ollama" in (p.name() or "").lower() for p in psutil.process_iter(attrs=["name"]))
        if is_running:
            return "Ollama is running (responding on port 11434)."
        else:
            return "Ollama is not running."

    _port_match = re.search(r"\bport\s+(\d{1,5})\b", msg_lower)
    if _port_match:
        port = int(_port_match.group(1))
        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail=f"Checking port {port}...")
        outcome = await tool_registry.run_tool("check_port_usage", {"port": port}, broadcast=manager.broadcast)
        if outcome.get("status") != "ok":
            return f"Could not check that port: {outcome.get('message')}"
        info = outcome["result"]
        if not info.get("available"):
            return f"Could not check port {port}: {info.get('reason', 'unknown reason')}."
        if not info.get("in_use"):
            return f"Nothing listening on port {port}."
        proc = info.get("process_name") or "an unknown process"
        pid_text = f" (PID {info['pid']})" if info.get("pid") else ""
        return f"Port {port} is in use by {proc}{pid_text}."

    if any(w in msg_lower for w in ("process", "processes", "what's running", "whats running", "tasks running")):
        await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Listing processes...")
        outcome = await tool_registry.run_tool("list_processes", {}, broadcast=manager.broadcast)
        if outcome.get("status") != "ok":
            return f"Could not list processes: {outcome.get('message')}"
        proc_result = outcome["result"]
        if not proc_result.get("available"):
            return f"Could not list processes: {proc_result.get('reason', 'unknown reason')}."
        processes = proc_result.get("processes", [])
        if not processes:
            return "No running processes found."
        lines = ["RUNNING PROCESSES (top by memory):", ""]
        for p in processes[:15]:
            mem = p.get("memory_percent") or 0.0
            lines.append(f"- {p.get('name', 'unknown')} (PID {p.get('pid')}) — {mem:.1f}% memory")
        return "\n".join(lines)

    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Reading system load...")
    outcome = await tool_registry.run_tool("system_monitor", {}, broadcast=manager.broadcast)
    if outcome.get("status") != "ok":
        return f"Could not read system load: {outcome.get('message')}"
    load = outcome["result"]
    if not load.get("available"):
        return f"Could not read system load: {load.get('reason', 'unknown reason')}."

    wants_analysis = any(w in msg_lower for w in (
        "compare", "previous", "consuming", "too much", "too many", "resources", "why", "explain", "model", "normal", "high"
    ))
    if wants_analysis:
        try:
            from app.pipeline import ask_ollama
        except ImportError:
            from pipeline import ask_ollama

        analysis_prompt = (
            f"The user asked: '{user_message}'\n\n"
            f"Current real-time system metrics:\n"
            f"- CPU Utilization: {load['cpu_percent']:.1f}%\n"
            f"- RAM Utilization: {load['memory_percent']:.1f}%\n"
            f"- Disk Utilization: {load['disk_percent']:.1f}%\n\n"
            f"Answer the user's specific analytical questions directly, evaluating whether the resource consumption "
            f"is normal or excessive for local AI operations, and provide clear reasoning in 2-3 concise sentences."
        )
        try:
            history = get_history(session_id, limit=6)
            reply = await asyncio.to_thread(ask_ollama, analysis_prompt, history[:-1] if history else [], None, memory_context)
            return f"CPU is at {load['cpu_percent']:.0f}% and memory at {load['memory_percent']:.0f}%. {reply}"
        except Exception as e:
            logger.warning(f"[system_monitor] Analysis generation error: {e}")

    return (
        f"CPU is at {load['cpu_percent']:.0f}%, memory at {load['memory_percent']:.0f}%, "
        f"and disk at {load['disk_percent']:.0f}%."
    )

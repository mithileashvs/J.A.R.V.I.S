"""
app/conversation/handlers/git_handler.py - Handler for Git and GitHub operations.
"""

import re
from typing import Optional, Any
from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.tools.terminal_tools import classify_command
import app.tools.git_tools as git_tools
try:
    from app.conversation import context_engine
except ImportError:
    import context_engine
from app.conversation.context_manager import context_manager
try:
    from app.core import debug_mode as debug_mode_module
except ImportError:
    import debug_mode as debug_mode_module
try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry


async def check_github_inspection(user_message: str, session_id: str) -> Optional[str]:
    """Check if message contains a GitHub repo URL and inspect it if present."""
    _github_repo = git_tools.extract_github_repo(user_message)
    if _github_repo:
        owner, repo = _github_repo
        await state_manager.set_state(
            JarvisState.EXECUTING, manager.broadcast, detail=f"Inspecting {owner}/{repo} on GitHub..."
        )
        outcome = await tool_registry.run_tool(
            "inspect_github_repo", {"owner": owner, "repo": repo}, broadcast=manager.broadcast
        )
        if outcome.get("status") != "ok":
            return f"Could not inspect repository: {outcome.get('message')}"
        context_engine.context_engine.record_action(session_id, f"Inspected GitHub repo {owner}/{repo}")
        return git_tools.format_github_inspection(outcome["result"])
    return None


def _validate_git_command_safety(user_message: str) -> Optional[str]:
    """Validate safety level of raw git commands before execution."""
    clean_git_cmd = re.sub(r"^(?:run|execute|check|please|show)\s+", "", user_message.strip(), flags=re.IGNORECASE).strip()
    if clean_git_cmd.lower().startswith("git ") or clean_git_cmd.lower() == "git":
        classification = classify_command(clean_git_cmd)
        if classification.level == "REJECTED":
            return f"Command rejected: {classification.reason}"
        if classification.level in ("DANGEROUS", "CONFIRM"):
            return f"Confirmation required: {classification.reason}"
    return None


async def _execute_git_action(action: str, cwd: Optional[str], user_message: str, ctx: Any, session_id: str) -> str:
    """Execute specific git operation and format result."""
    if action == "merge_conflict":
        target_file = debug_mode_module.guess_target_file(user_message, ctx)
        if not target_file:
            return "Which file has the conflict? None named in message."
        result = await git_tools.analyze_merge_conflict(target_file)
        return result.to_text()

    if action == "commit_message":
        result = await git_tools.generate_commit_message(cwd)
        if not result.get("available"):
            return f"Could not generate commit message: {result.get('reason')}"
        if not result.get("message"):
            return result.get("reason", "Nothing to describe — no changes found.")
        return f"Proposed commit message ({result.get('source')} changes) — `git commit` not run:\n\n{result['message']}"

    if action == "log":
        result = await git_tools.git_log(cwd)
        if not result.get("available"):
            return f"Could not read commit log: {result.get('reason')}"
        commits = result.get("commits", [])
        if not commits:
            return "No commits yet."
        return "\n".join(f"{c['hash']} — {c['message']} ({c['author']}, {c['when']})" for c in commits)

    if action == "branch":
        result = await git_tools.git_branch(cwd)
        if not result.get("available"):
            return f"Could not check branches: {result.get('reason')}"
        current = result.get("current") or "unknown"
        others = [b["name"] for b in result.get("branches", []) if not b["current"]]
        return f"On '{current}'." + (f" Other branches: {', '.join(others)}." if others else "")

    if action == "diff":
        result = await git_tools.git_diff(cwd)
        if not result.available:
            return f"Could not get diff: {result.reason}"
        if not result.diff_text or not result.diff_text.strip():
            return f"No unstaged changes. ({result.stat_summary})"
        return f"{result.stat_summary}\n\n{result.diff_text}"

    result = await git_tools.generate_change_summary(cwd)
    if not result.get("available"):
        return f"Could not summarize changes: {result.get('reason')}"
    context_engine.context_engine.record_action(session_id, f"Checked Git status ({action})")
    return result["summary_text"]


async def handle_git(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.GIT requests."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Checking Git...")
    safety_err = _validate_git_command_safety(user_message)
    if safety_err:
        return safety_err

    action = git_tools.route_git_request(user_message)
    ctx = context_manager.gather(session_id=session_id)
    return await _execute_git_action(action, ctx.active_project_path, user_message, ctx, session_id)

"""
app/conversation/handlers/code_handler.py - Handlers for Intent.CODE_ANALYSIS and Intent.CODE_EXPLANATION.
"""

import asyncio
import glob
import os
import re
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.core.state import state_manager, JarvisState
from app.ws.manager import manager
from app.conversation.context_manager import context_manager
from app.ai.persona import say
from app.ai.reasoning_sanitizer import strip_reasoning_traces
from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE
from app.ai.llm_orchestrator import _chat_call

try:
    from app.tools import code_analysis
except ImportError:
    import code_analysis

try:
    from app.ai import model_selector
except ImportError:
    import model_selector

try:
    from app.core import debug_mode as debug_mode_module
except ImportError:
    import debug_mode as debug_mode_module

try:
    from app.tools.tool_registry import tool_registry
except ImportError:
    from tool_registry import tool_registry

try:
    from app.conversation import context_engine
except ImportError:
    import context_engine

try:
    from app.memory import get_history
except ImportError:
    from memory import get_history

try:
    from app.automation.workflow_engine import workflow_engine, WorkflowStatus
except ImportError:
    from workflow_engine import workflow_engine, WorkflowStatus


async def handle_code_analysis(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.CODE_ANALYSIS."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Analyzing code...")
    ctx = context_manager.gather(session_id=session_id)

    # Case 1: Inline code supplied in user message
    has_inline, inline_code, extracted_restrictions = code_analysis.extract_inline_code(user_message)
    if has_inline:
        review_prompt = (
            f"The user requested: '{user_message}'\n\n"
            f"Code to review:\n```\n{inline_code}\n```\n\n"
            f"Provide a clear, expert code review analyzing correctness, readability, "
            f"potential bugs or edge cases, security implications, and performance considerations based on the user's request. "
            f"CRITICAL SAFETY RULE: Under no circumstances execute, run, or attempt to run this code."
        )
        if extracted_restrictions:
            review_prompt += f"\nActive User Restrictions: {', '.join(extracted_restrictions)}."

        static_findings = ""
        try:
            py_issues = code_analysis._analyze_python(inline_code, "<inline>")
            if py_issues:
                static_findings = "\n\nConfirmed Static Issues:\n" + "\n".join(f"- Line {iss.line}: {iss.message}" for iss in py_issues)
        except Exception:
            pass

        history = get_history(session_id, limit=6)
        try:
            from app.pipeline import ask_ollama
        except ImportError:
            from pipeline import ask_ollama

        reply = await asyncio.to_thread(
            ask_ollama,
            review_prompt,
            history[:-1] if history else [],
            None,
            memory_context,
        )
        context_engine.context_engine.record_action(session_id, "Reviewed inline code snippet")
        if static_findings:
            return f"{strip_reasoning_traces(reply)}{static_findings}"
        return strip_reasoning_traces(reply)

    # Case 2: Explicit file analysis
    target_file = debug_mode_module.guess_target_file(user_message, ctx)
    proj_root = ctx.active_project_path or os.getcwd()
    explicit_proj_search = any(w in user_message.lower() for w in (
        "in my project", "in this project", "in the project", "in repo", "in the repo",
        "in repository", "find implementation", "locate implementation", "where is the"
    ))
    if not target_file and explicit_proj_search:
        candidates = []
        for pattern in ("*auth*.py", "*security*.py", "*login*.py", "*token*.py", "*session*.py", "*.py"):
            candidates.extend(glob.glob(os.path.join(proj_root, "**", pattern), recursive=True))
        candidates = [f for f in set(candidates) if os.path.isfile(f) and not any(ign in f for ign in ("venv", ".git", "__pycache__", "node_modules"))]
        if candidates:
            def score_file(fp: str) -> int:
                base = os.path.basename(fp).lower()
                s = 0
                if "auth" in base: s += 10
                if "security" in base: s += 8
                if "login" in base: s += 6
                if fp.endswith(".py"): s += 2
                return s
            candidates.sort(key=score_file, reverse=True)
            target_file = candidates[0]

    if not target_file:
        return "Ready to analyze code — which file did you mean, or please paste the code snippet to review."
    try:
        analysis = code_analysis.analyze_file(target_file)
        context_engine.context_engine.record_action(session_id, f"Analyzed {os.path.basename(target_file)}")
        if any(w in user_message.lower() for w in ("security", "vulnerability", "suggest", "fix", "problems")):
            with open(target_file, "r", encoding="utf-8", errors="replace") as f:
                file_code = f.read()[:3000]
            sec_prompt = (
                f"The user asked: '{user_message}'\n\n"
                f"File: {os.path.basename(target_file)}\n"
                f"Code:\n```\n{file_code}\n```\n\n"
                f"Identify any security issues or vulnerabilities in this implementation and suggest fixes. "
                f"Strictly honor the user's constraint: do NOT modify any files."
            )
            history = get_history(session_id, limit=6)
            try:
                from app.pipeline import ask_ollama
            except ImportError:
                from pipeline import ask_ollama
            reply = await asyncio.to_thread(ask_ollama, sec_prompt, history[:-1] if history else [], None, memory_context)
            return f"### Security Analysis: {os.path.basename(target_file)}\n\n{reply}"

        return analysis.to_text()
    except (FileNotFoundError, ValueError) as e:
        return say("err_generic", error=f"could not analyze: {e}")


async def handle_code_explanation(
    routed: Intent,
    intent_result: Any,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Handle Intent.CODE_EXPLANATION."""
    await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Preparing explanation...")
    ctx = context_manager.gather(session_id=session_id)
    selected_model = model_selector.select_model(Intent.CODE_EXPLANATION)
    mode = getattr(intent_result, "mode", None) or "TECHNICAL"

    # Case 3: Inline code explanation
    has_inline, inline_code, extracted_restrictions = code_analysis.extract_inline_code(user_message)
    if has_inline:
        unit = code_analysis.CodeUnit(
            kind="snippet",
            name="inline_snippet",
            source=inline_code,
            start_line=1,
            end_line=len(inline_code.splitlines()),
        )

        line_count = len(inline_code.strip().splitlines())
        char_count = len(inline_code.strip())
        deep_review_triggers = (
            "review", "audit", "security", "vulnerability", "refactor",
            "optimize", "line by line", "in depth", "detailed", "deep dive"
        )
        lower_msg = user_message.lower()
        wants_deep = any(t in lower_msg for t in deep_review_triggers)
        is_tiny_snippet = (line_count <= 5 and char_count <= 250) and not wants_deep

        prompt = code_analysis.build_explanation_prompt(unit, mode, short_answer=is_tiny_snippet)
        if extracted_restrictions:
            prompt += f"\n\nStrictly honor user restrictions: {', '.join(extracted_restrictions)}. Never execute code."

        opts = get_ollama_options("code_explain", {
            "num_predict": 120 if is_tiny_snippet else 300,
            "temperature": 0.2 if is_tiny_snippet else 0.7,
        })

        response = await asyncio.to_thread(
            _chat_call,
            get_ollama_client(60.0),
            model=selected_model,
            messages=[{"role": "user", "content": prompt}],
            options=opts,
            keep_alive=DEFAULT_KEEP_ALIVE,
            think=False,
        )
        context_engine.context_engine.record_action(session_id, "Explained inline code snippet")
        return strip_reasoning_traces(response["message"]["content"])

    target_file = debug_mode_module.guess_target_file(user_message, ctx)

    if not target_file:
        _design_words = ("color scheme", "dark mode", "light mode", "theme", "restyle", "redesign", "color palette", "look and feel")
        if any(w in user_message.lower() for w in _design_words) and ctx.active_project_path:
            candidate = os.path.join(ctx.active_project_path, "design_tokens.css")
            if os.path.isfile(candidate):
                await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Updating the design...")
                try:
                    with open(candidate, "r", encoding="utf-8") as f:
                        current_css = f.read()
                    response = await asyncio.to_thread(
                        _chat_call,
                        get_ollama_client(60.0),
                        model=selected_model,
                        messages=[{
                            "role": "system",
                            "content": (
                                "This is a project's design tokens file (CSS custom properties). "
                                "Apply the user's requested change and return the COMPLETE updated "
                                "file — every existing variable that isn't part of the change must "
                                "still be present, just the ones relevant to the request changed. "
                                "Respond with ONLY the raw CSS, no explanation, no code fences."
                            ),
                        }, {
                            "role": "user",
                            "content": f"Current file:\n{current_css}\n\nRequested change: {user_message}",
                        }],
                        options=get_ollama_options("code"),
                        keep_alive=DEFAULT_KEEP_ALIVE,
                        think=False,
                    )
                    new_css = strip_reasoning_traces(response["message"]["content"]).strip()
                    fence = re.match(r"^```\w*\n(.*)```$", new_css, re.DOTALL)
                    if fence:
                        new_css = fence.group(1).strip()
                except Exception as e:
                    return say("err_generic", error=f"could not update design: {e}")

                outcome = await tool_registry.run_tool(
                    "apply_fix",
                    {"file_path": candidate, "new_content": new_css, "description": user_message},
                    broadcast=manager.broadcast,
                )
                if outcome.get("status") == "pending_confirmation":
                    return f"I've prepared the design update — {outcome.get('message', 'confirm to apply it.')}"
                if outcome.get("status") != "ok":
                    return f"Could not apply design update: {outcome.get('message')}"
                return "Updated design tokens — all pages using them will reflect the change."

    if not target_file:
        _project_words = ("project", "website", "web app", "webapp", "web page", "webpage", "a site")
        if any(w in user_message.lower() for w in _project_words):
            await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Planning the project...")
            wf = workflow_engine.create_workflow(
                "web_project",
                user_request=user_message,
                goal="Scaffold a multi-file project",
                project_path=ctx.active_project_path,
                session_id=session_id,
            )
            result = await workflow_engine.run(wf.id, broadcast=manager.broadcast)
            if result.status == WorkflowStatus.WAITING_FOR_PERMISSION:
                preview = workflow_engine.pending_steps_preview(wf.id)
                actions_text = "\n".join(f"{p['index']}. {p['description']}" for p in preview)
                return (
                    f"{result.steps[0].result}\n\nI'll need your go-ahead to create these files:\n{actions_text}\n\n"
                    'Choose: "approve all" / "approve 1" / "reject"'
                )
            if result.status == WorkflowStatus.COMPLETED:
                return result.steps[-1].result or result.to_report()
            return (
                f"Could not finish ({result.stopped_reason or result.status.value}):\n\n"
                f"{result.to_report()}"
            )

        _save_run_words = ("save", "run it", "run this", "run the", "execute", "test it")
        if any(w in user_message.lower() for w in _save_run_words):
            await state_manager.set_state(JarvisState.EXECUTING, manager.broadcast, detail="Writing and running the code...")
            wf = workflow_engine.create_workflow(
                "code_task",
                user_request=user_message,
                goal="Generate, save, and run code",
                project_path=ctx.active_project_path,
                session_id=session_id,
            )
            result = await workflow_engine.run(wf.id, broadcast=manager.broadcast)
            if result.status == WorkflowStatus.WAITING_FOR_PERMISSION:
                preview = workflow_engine.pending_steps_preview(wf.id)
                actions_text = "\n".join(f"{p['index']}. {p['description']}" for p in preview)
                return (
                    f"{result.steps[0].result}\n\nI'll need your go-ahead for:\n{actions_text}\n\n"
                    'Choose: "approve all" / "approve 1" / "reject"'
                )
            if result.status == WorkflowStatus.COMPLETED:
                return result.steps[-1].result or result.to_report()
            return (
                f"Could not finish ({result.stopped_reason or result.status.value}):\n\n"
                f"{result.to_report()}"
            )

        try:
            response = await asyncio.to_thread(
                _chat_call,
                get_ollama_client(60.0),
                model=selected_model,
                messages=[{
                    "role": "system",
                    "content": (
                        "Write clean, correct, working code for the user's request. "
                        "Put the code in a fenced Markdown code block with the correct "
                        "language tag. Follow the code with a short (1-3 sentence) plain-"
                        "English explanation of how it works — do not pad this with filler."
                    ),
                }, {
                    "role": "user", "content": user_message,
                }],
                options=get_ollama_options("code"),
                keep_alive=DEFAULT_KEEP_ALIVE,
                think=False,
            )
            context_engine.context_engine.record_action(session_id, "Generated new code from scratch")
            return strip_reasoning_traces(response["message"]["content"])
        except Exception as e:
            return say("err_generic", error=f"trouble generating: {e}")

    try:
        unit = code_analysis.extract_unit(target_file)
        prompt = code_analysis.build_explanation_prompt(unit, mode)
        response = await asyncio.to_thread(
            _chat_call,
            get_ollama_client(60.0),
            model=selected_model,
            messages=[{"role": "user", "content": prompt}],
            options=get_ollama_options("code_explain"),
            keep_alive=DEFAULT_KEEP_ALIVE,
            think=False,
        )
        return strip_reasoning_traces(response["message"]["content"])
    except (FileNotFoundError, ValueError) as e:
        return say("err_generic", error=f"could not explain: {e}")

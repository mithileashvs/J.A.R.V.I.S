"""
"code_task" workflow — the actual "write it, save it, run it, show me
what happened" chain, as ONE request instead of three separate tool
calls. This is what makes create_file/run_python_snippet (added just
before this) feel like an assistant that DOES things end to end,
rather than a set of tools you have to drive one at a time yourself.

Same "conditionally set a later step's tool_name from an earlier
step's handler" technique workflows/dev_env_prep.py already uses for
its install step — generate_code decides the filename and command
once, then late-binds both the save and run steps. Nothing here
bypasses or duplicates the Permission Manager: both the save and the
run are real CONFIRM-tier tool_registry calls, so the workflow lands
in WAITING_FOR_PERMISSION and stops there exactly like every other
tool-backed step in this codebase, same as project_review/
dev_env_prep already do.

Deliberately narrow scope for a first version: one file, no multi-file
projects, Python only for the "run" step (the save step itself has no
language restriction — a .py, .html, whatever extension the filename
implies all save fine, only the auto-run step assumes Python). A
non-Python request still gets the code generated and saved; it just
won't auto-run, and reports that plainly rather than pretending to.
"""

from __future__ import annotations

import os
import re
import sys
import time

try:
    from app.automation.workflow_engine import StepResult, Workflow, WorkflowKindSpec, WorkflowStep, workflow_engine
except ImportError:
    from workflow_engine import StepResult, Workflow, WorkflowKindSpec, WorkflowStep, workflow_engine


def _data(workflow: Workflow) -> dict:
    return workflow.__dict__.setdefault("_code_task_data", {})


def _build_steps(**_kwargs) -> list[WorkflowStep]:
    return [
        WorkflowStep("Generate the code", handler_key="generate_code"),
        # Deliberately no tool_name yet — late-bound by generate_code
        # below, exactly like dev_env_prep.py's install step (same
        # "engine treats no tool_name/handler_key as a no-op DONE step"
        # escape hatch if generation fails and there's nothing to save).
        WorkflowStep("Save the file (requires your permission)"),
        WorkflowStep("Run it (requires your permission)"),
        WorkflowStep("Report the result", handler_key="report_result"),
    ]


def _extract_code_block(text: str) -> tuple[str, str]:
    """Pull the first fenced code block out of the model's response,
    plus its language tag if present. Falls back to the whole response
    verbatim if the model didn't fence it — never silently drops
    content the model actually produced."""
    match = re.search(r"```(\w*)\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip().lower(), match.group(2).strip()
    return "", text.strip()


def _pick_filename(user_message: str, language: str, workflow: Workflow) -> str:
    """
    Looks for an explicit path-like token in the user's message first
    (the same evidence-based check debug_mode.guess_target_file uses
    for its own message-text half — not a new keyword rule). Does NOT
    call guess_target_file directly: that function's fallback path
    reads ctx.relevant_file_paths, and there's no real session context
    object available inside a workflow step, so calling it with
    ctx=None would crash the moment nothing path-like is in the
    message (the common case for "write a function to reverse a
    string"). Falls back to a clearly-marked generated name only when
    the user didn't name one, saved into the active project directory
    if one is set, otherwise the current working directory.
    """
    path_pattern = re.compile(r'[\w./\\-]+\.\w{1,5}')
    candidates = [m for m in path_pattern.findall(user_message) if "." in m and len(m) > 4]
    named = candidates[0] if candidates else None

    ext = {"python": "py", "py": "py", "javascript": "js", "js": "js",
           "html": "html", "java": "java", "c": "c", "cpp": "cpp"}.get(language, "py")
    base = named or f"jarvis_generated_{int(time.time())}.{ext}"
    if workflow.project_path and not os.path.isabs(base):
        return os.path.join(workflow.project_path, base)
    return base


async def _generate_code(workflow: Workflow, step: WorkflowStep) -> StepResult:
    import model_selector
    from reasoning_sanitizer import strip_reasoning_traces
    from intent_router import Intent
    from app.config import CODING_MODEL, TEXT_MODEL

    # DEF-CODE-01 FIX: dynamically select model or fallback to TEXT_MODEL if CODING_MODEL is empty
    selected_model = (
        model_selector.select_model(Intent.CODE_GENERATION)
        if hasattr(model_selector, "select_model")
        else (CODING_MODEL or TEXT_MODEL or "qwen3.5:4b")
    )

    try:
        from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE
        from app.ai.llm_orchestrator import _chat_call
        response = _chat_call(
            get_ollama_client(60.0),
            model=selected_model,
            messages=[{
                "role": "system",
                "content": (
                    "Write clean, correct, working code for the user's request. "
                    "Put the code in a single fenced Markdown code block with the "
                    "correct language tag. Do not include any explanation outside the block."
                ),
            }, {"role": "user", "content": workflow.user_request}],
            options=get_ollama_options("code"),
            keep_alive=DEFAULT_KEEP_ALIVE,
            think=False,
        )
        raw = strip_reasoning_traces(response["message"]["content"])
    except Exception as e:
        return StepResult(summary=f"Could not generate code: {e}", verified_success=False, error=str(e))

    language, code = _extract_code_block(raw)
    if not code.strip():
        return StepResult(summary="The model returned no usable code.", verified_success=False, error="empty generation")

    file_path = _pick_filename(workflow.user_request, language, workflow)
    data = _data(workflow)
    data["file_path"] = file_path
    data["code"] = code
    data["language"] = language

    save_step = workflow.steps[1]
    save_step.tool_name = "create_file"
    save_step.tool_args = {"file_path": file_path, "content": code}

    # Auto-run only for Python — see module docstring. Other languages
    # still get generated + saved; the run step just stays a no-op.
    if language in ("python", "py", ""):
        run_step = workflow.steps[2]
        run_step.tool_name = "run_terminal_command"
        run_step.tool_args = {"command": f"{sys.executable} {file_path}"}

    text = f"Generated {len(code.splitlines())} line(s) of {language or 'code'}, to be saved as `{os.path.basename(file_path)}`."
    return StepResult(summary=text, verified_success=True, evidence=text)


async def _report_result(workflow: Workflow, step: WorkflowStep) -> StepResult:
    import ast

    data = _data(workflow)
    file_path = data.get("file_path", "the file")
    save_step, run_step = workflow.steps[1], workflow.steps[2]

    lines = [f"Saved as `{os.path.basename(file_path)}`."]
    if run_step.tool_name and run_step.result:
        # run_step.result is workflow_engine.py's str(dict) of
        # run_terminal_command's real output (the engine stringifies
        # every tool-backed step's raw result the same way for every
        # workflow — not something to special-case here). Parsed back
        # with ast.literal_eval (safe: this is our own tool's dict
        # output, not arbitrary/untrusted text) to show clean stdout
        # instead of a raw Python dict repr; falls back to the raw
        # string if parsing ever fails, so formatting can't hide the
        # real result.
        try:
            parsed = ast.literal_eval(run_step.result)
            stdout = (parsed.get("stdout") or "").strip()
            stderr = (parsed.get("stderr") or "").strip()
            exit_code = parsed.get("exit_code")
            if exit_code == 0:
                lines.append(f"\nRan successfully. Output:\n```\n{stdout or '(no output)'}\n```")
            else:
                lines.append(f"\nRan with exit code {exit_code}. Error output:\n```\n{stderr or stdout or '(no output)'}\n```")
        except (ValueError, SyntaxError):
            lines.append(f"\nOutput:\n```\n{run_step.result}\n```")
    elif run_step.tool_name is None:
        lines.append(f"\n(Not auto-run — {data.get('language') or 'this language'} isn't set up for automatic execution yet.)")
    text = "\n".join(lines)
    return StepResult(summary=text, verified_success=save_step.outcome is not None, evidence=text)


workflow_engine.register_kind(WorkflowKindSpec(
    name="code_task",
    build_steps=_build_steps,
    handlers={
        "generate_code": _generate_code,
        "report_result": _report_result,
    },
))

"""
Multi-Clause Command Execution Engine (Phase 4 Task 7 & Sprint 1 Audit Remediation).

Conservative sequential execution of multi-action user requests joined by
sequential connectives ("and then", "then", "after that", ", and", ";", "and", ",").
Enforces Phase 1 action verb requirements, sequence-wide negative constraints,
mixed chat and tool clauses, destructive command approval pause gates, failure halt,
and concise partial failure reporting.
"""

from __future__ import annotations

import re
import logging
from typing import Optional, Any

logger = logging.getLogger("jarvis.multi_clause")

# Phase 1 verb list for action and query verification
_ACTION_VERBS = re.compile(
    r"\b(?:"
    r"open|launch|close|kill|run|execute|create|delete|write|remind|set|"
    r"git|take|check|search|find|list|show|build|test|start|stop|deploy|status|"
    r"explain|propose|summarize|draft|inspect|identify|analyze|diagnose|review|weather|what|how|why|tell|preferences|do|fix|apply"
    r")\b",
    re.IGNORECASE,
)

# Negative constraint patterns
_NEGATIVE_CONSTRAINT_PATTERNS = [
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:modify|modifying|edit|editing|change|changing|write|writing|touch|touching|overwrit\w*)\s+(?:any\s+)?files?\b",
            re.IGNORECASE,
        ),
        "NO_MODIFY_FILES",
        "don't modify any files",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:delet\w*|remov\w*|drop\w*|eras\w*|wip\w*|clean\w*)(?:\s+(?:any\s+)?(?:files?|directories|folders?|everything|anything|them))?\b",
            re.IGNORECASE,
        ),
        "NO_DELETE",
        "without deleting",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:run\w*|execut\w*)\s+(?:any\s+)?tests?\b",
            re.IGNORECASE,
        ),
        "NO_RUN_TESTS",
        "do not run tests",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:run\w*|execut\w*)\s+(?:any\s+)?(?:commands?|tools?|scripts?|code|terminal)\b",
            re.IGNORECASE,
        ),
        "NO_EXECUTE_COMMANDS",
        "do not run commands",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:commit\w*|push\w*)\b",
            re.IGNORECASE,
        ),
        "NO_COMMIT_OR_PUSH",
        "do not commit",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:stage|staging|git\s+add)(?:\s+(?:anything|files?|them))?\b",
            re.IGNORECASE,
        ),
        "NO_STAGE",
        "do not stage anything",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:apply|applying|fix|fixing|patch\w*)(?:\s+(?:it|them|anything|fixes?|changes?))?\b",
            re.IGNORECASE,
        ),
        "NO_APPLY",
        "do not apply it",
    ),
    (
        re.compile(
            r"\b(?:only\s+inspect|inspect\s+only|only\s+view|read\s+only|without\s+changing(?:\s+files?)?)\b",
            re.IGNORECASE,
        ),
        "ONLY_INSPECT",
        "only inspect / without changing files",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:install\w*|pip\s+install|npm\s+install)(?:\s+(?:anything|packages?|dependencies|models?))?\b",
            re.IGNORECASE,
        ),
        "NO_INSTALL",
        "do not install anything",
    ),
    (
        re.compile(
            r"\b(?:don't|do\s+not|never|without)\s+(?:download\w*|pull\w*)(?:\s+(?:anything|models?|files?))?\b",
            re.IGNORECASE,
        ),
        "NO_DOWNLOAD",
        "do not download anything",
    ),
]


def split_clauses(text: str) -> list[str]:
    """
    Split a command string on sequential and conversational joiners:
    'and then', 'then', 'after that', ', and', ';',
    as well as comma and 'and' before action/query verbs.
    Never splits inside quotes ('...', \"...\"), backticks (`...`), or file paths.
    """
    if not text or not text.strip():
        return []

    protected_spans: list[tuple[int, int]] = []

    # 1. Backticks and quotes
    for m in re.finditer(r'(`{1,3})[\s\S]*?\1|"[^"]*"|\'[^\']*\'', text):
        protected_spans.append(m.span())

    # 2. File paths (Windows and Unix paths without unquoted spaces)
    for m in re.finditer(r'(?:[a-zA-Z]:[\\/]|(?:\.{1,2}[\\/])|[\\/])[\w\.\-]+|\b[\w\.\-]+\\[\w\.\-\\]+', text):
        protected_spans.append(m.span())

    # 3. Action idioms that must not be split across 'and': 'save [it] and run [it]', 'build and run', 'save and test'
    for m in re.finditer(r'\b(?:save|build)\s+(?:it\s+)?and\s+(?:run|test|execute)(?:\s+it)?\b', text, re.IGNORECASE):
        protected_spans.append(m.span())

    def is_protected(pos: int) -> bool:
        return any(start <= pos < end for start, end in protected_spans)

    # Joiner regexes ordered by specificity
    joiners = [
        re.compile(r"\band\s+then\b", re.IGNORECASE),
        re.compile(r"\bafter\s+that\b", re.IGNORECASE),
        re.compile(r",\s*and\b", re.IGNORECASE),
        re.compile(r"\bthen\b", re.IGNORECASE),
        re.compile(r";"),
        re.compile(r"\s*,\s*(?=(?:and\b|then\b|first\b|explain\b|propose\b|check\b|show\b|list\b|inspect\b|identify\b|analyze\b|diagnose\b|review\b|run\b|what\b|how\b|summarize\b|draft\b|create\b|write\b|do\b|fix\b|apply\b))", re.IGNORECASE),
        re.compile(r"\s+\band\b\s+(?=(?:first\b|what\b|how\b|who\b|where\b|when\b|run\b|check\b|show\b|list\b|inspect\b|identify\b|analyze\b|diagnose\b|review\b|draft\b|propose\b|summarize\b|explain\b|git\b|open\b|launch\b|do\b|fix\b|apply\b|execute\b))", re.IGNORECASE),
    ]

    split_points: list[tuple[int, int]] = []
    pos = 0
    while pos < len(text):
        if is_protected(pos):
            pos += 1
            continue
        matched = False
        for pat in joiners:
            m = pat.match(text, pos)
            if m:
                split_points.append((m.start(), m.end()))
                pos = m.end()
                matched = True
                break
        if not matched:
            pos += 1

    if not split_points:
        return [text.strip()]

    clauses: list[str] = []
    last_idx = 0
    for s_start, s_end in split_points:
        clause = text[last_idx:s_start].strip(" ;,")
        if clause:
            clauses.append(clause)
        last_idx = s_end
    tail = text[last_idx:].strip(" ;,")
    if tail:
        clauses.append(tail)

    return clauses


def extract_negative_constraints(text: str) -> tuple[str, list[dict[str, str]]]:
    """
    Extract sequence-wide negative constraints from the message.
    Returns cleaned message and a list of constraint dictionaries:
    [{'key': 'NO_DELETE', 'description': 'without deleting', 'matched': 'without deleting'}]
    """
    constraints: list[dict[str, str]] = []
    cleaned_text = text
    for pat, key, desc in _NEGATIVE_CONSTRAINT_PATTERNS:
        m = pat.search(cleaned_text)
        if m:
            constraints.append({"key": key, "description": desc, "matched": m.group(0)})
            cleaned_text = pat.sub("", cleaned_text)

    # Clean up dangling conjunctions like ", but" or " but "
    cleaned_text = re.sub(r"\bbut\s*,?\s*", "", cleaned_text)
    cleaned_text = re.sub(r",\s*,", ",", cleaned_text)
    cleaned_text = re.sub(r"\s*,\s*but\s*$", "", cleaned_text).strip(" ;,")
    return cleaned_text, constraints


def is_pure_negative_constraint(text: str) -> bool:
    """True if clause is just a negative constraint rather than an action step."""
    clean = text.strip().lower()
    return bool(re.match(r"^(?:but\s+)?(?:don't|do\s+not|never|without)\b", clean))


def is_ambiguous_clause(clause: str) -> bool:
    """True if a clause is ambiguous and requires user clarification (e.g., 'do it', 'fix it')."""
    clean = clause.strip().lower()
    return bool(re.match(r"^(?:please\s+|just\s+)?(?:do)\s+(?:it|this|that)\b\s*\??$", clean))


def violates_constraint(clause: str, constraints: list[dict[str, str]]) -> tuple[bool, str]:
    """
    Checks if a given clause violates any active sequence-wide negative constraints.
    Returns (violates: bool, constraint_description: str).
    """
    lower = clause.lower()
    for c in constraints:
        key = c.get("key")
        desc = c.get("description", "negative constraint")
        if key == "NO_MODIFY_FILES":
            if any(w in lower for w in ("create file", "write to file", "modify", "edit", "touch ", "echo >", "cat >")) or any(g in lower for g in ("git clean", "git reset", "git checkout --")):
                return True, desc
        elif key == "NO_DELETE":
            if any(w in lower for w in ("delete", "remove", "rm ", "del ", "rd ", "rmdir", "clean", "drop", "erase")):
                return True, desc
        elif key == "NO_RUN_TESTS":
            if any(w in lower for w in ("pytest", "unittest", "npm test", "run test", "test")):
                return True, desc
        elif key == "NO_EXECUTE_COMMANDS":
            if any(w in lower for w in ("run", "execute", "exec", "terminal", "powershell", "cmd", "bash", "pytest", "python ", "npm ", "node ")):
                return True, desc
        elif key == "NO_COMMIT_OR_PUSH":
            if any(w in lower for w in ("commit", "push")):
                return True, desc
        elif key == "NO_STAGE":
            if any(w in lower for w in ("git add", "stage ", "git stage")):
                return True, desc
        elif key == "NO_APPLY":
            if any(w in lower for w in ("apply fix", "apply_fix", "apply it", "apply changes")):
                return True, desc
        elif key == "ONLY_INSPECT":
            if any(w in lower for w in ("apply", "modify", "delete", "write", "commit", "push", "stage", "git add", "install")):
                return True, desc
        elif key == "NO_INSTALL":
            if any(w in lower for w in ("pip install", "npm install", "apt install", "brew install", "install ")):
                return True, desc
        elif key == "NO_DOWNLOAD":
            if any(w in lower for w in ("download", "wget ", "curl ", "ollama pull", "git clone")):
                return True, desc

    return False, ""


def parse_conditional_instruction(text: str) -> Optional[dict[str, Optional[str]]]:
    """
    Parse conditional instructions such as 'If the tests pass, prepare a summary'
    or 'If X succeeds, run Y, otherwise report Z'.
    Returns None if the text is not conditional.
    """
    m = re.match(
        r"^\s*if\s+(.+?)(?:,\s*(?:then\s+)?|\s+then\s+)(.+?)(?:\s*(?:,?\s*(?:else|otherwise)\s*,?\s*(.+)))?$",
        (text or "").strip(),
        re.IGNORECASE,
    )
    if not m:
        return None
    return {
        "condition": m.group(1).strip(),
        "then_clause": m.group(2).strip(),
        "else_clause": m.group(3).strip() if m.group(3) else None,
    }


def check_clause_action_verb(clause: str) -> bool:
    """Verify that a clause contains at least one action or query verb."""
    return bool(_ACTION_VERBS.search(clause))


def build_multi_clause_report(
    plan_steps: list[dict[str, Any]],
    failed_step: Optional[int],
    failure_reason: Optional[str],
    executed_results: list[str],
) -> str:
    """
    Builds a concise, honest report according to Task 7 specification:
    Success:
      "All N steps completed successfully:
       1. <summary>
       2. <summary>"
    Failure mid-way / constraint violation:
      "2 of 3 done — failed at step 3: <reason>; not run: <step>"
    """
    total = len(plan_steps)
    if failed_step is not None:
        completed_count = failed_step - 1
        not_run_clauses = [s["clause"] for s in plan_steps[failed_step:]]
        not_run_str = f"; not run: {', '.join(not_run_clauses)}" if not_run_clauses else ""
        reason = failure_reason or "unknown failure"
        return f"{completed_count} of {total} done — failed at step {failed_step}: {reason}{not_run_str}"

    summaries: list[str] = []
    for idx, res in enumerate(executed_results):
        first_line = res.strip().split("\n")[0]
        summaries.append(f"{idx + 1}. {first_line}")

    return f"All {total} steps completed successfully:\n" + "\n".join(summaries)


import asyncio
import time
from datetime import datetime, timezone
from app.conversation.turn_context import TurnResult
from app.conversation.turn_helpers import ExecutionPath
from app.conversation.intent_router import route_intent
from app.core import session_context
from app.tools.permissions import permission_manager
from app.tools.tool_registry import tool_registry
from app.tools import terminal_tools
from app.ws.manager import manager
from app.memory import save_message
from app.ai import model_selector
import app.config as config


def _check_step_failure(step_reply: str, step_start_time: float) -> tuple[bool, Optional[str]]:
    """Check whether a step execution resulted in an error or command failure."""
    lower_reply = (step_reply or "").lower()
    last_cmd = terminal_tools.get_result_since(step_start_time)
    outcome_code = last_cmd.exit_code if (last_cmd and last_cmd.exit_code is not None) else 0
    is_failure = (
        lower_reply.startswith(("could not", "cannot", "failed", "error", "command failed"))
        or bool(re.search(r"exit code\s+([1-9]\d*)", lower_reply))
        or outcome_code != 0
        or "(exit code " in lower_reply
        or "not a git repository" in lower_reply
    )
    if is_failure:
        return True, step_reply.split("\n")[0]
    return False, None


async def _execute_single_clause_step(
    clause: str,
    c_res: Any,
    c_routed: Any,
    session_id: str,
    history: list,
    active_deps: Any,
    handler: Any,
    ask_ollama_fn: Any,
    persona_filter_fn: Any,
    memory_context: Any,
    handled_intents: set,
    exec_path: Any,
) -> tuple[str, bool, Optional[str]]:
    """Execute a single clause via handled intent or LLM fallback.
    Returns (step_reply, is_confirmation_required, failure_reason).
    """
    step_start_time = time.monotonic()
    if c_routed in handled_intents:
        step_reply = await handler(c_routed, c_res, clause, session_id, memory_context=memory_context)
    else:
        c_model = model_selector.select_model(c_routed)
        step_reply = await asyncio.to_thread(
            ask_ollama_fn,
            clause,
            history,
            c_model,
            memory_context,
            exec_path,
        )
        step_reply = persona_filter_fn(step_reply)

    lower_reply = (step_reply or "").lower()
    if "requires confirmation:" in lower_reply or "pending_confirmation" in lower_reply:
        return step_reply, True, None

    is_failure, failure_reason = _check_step_failure(step_reply, step_start_time)
    return step_reply, False, failure_reason


async def execute_multi_clause_steps(
    steps_to_run: list[tuple[int, str, Any, Any]],
    plan_steps: list[dict[str, Any]],
    executed_results: list[str],
    seq_constraints: list[dict[str, str]],
    session_id: str,
    history: list,
    active_deps: Any,
    handler: Any,
    ask_ollama_fn: Any,
    persona_filter_fn: Any,
    memory_context: Any,
    handled_intents: set,
    exec_path: Any,
) -> tuple[Optional[int], Optional[str], bool, Optional[str]]:
    """Sequential executor for multi-clause steps.
    Returns (failed_step, failure_reason, paused_for_approval, paused_reply).
    """
    for i, c, c_res, c_routed in steps_to_run:
        violated, desc = violates_constraint(c, seq_constraints)
        if violated:
            plan_steps[i]["status"] = "blocked"
            return i + 1, f"Blocked by sequence-wide constraint: {desc}", False, None

        plan_steps[i]["status"] = "executing"
        step_reply, is_conf, failure_reason = await _execute_single_clause_step(
            clause=c,
            c_res=c_res,
            c_routed=c_routed,
            session_id=session_id,
            history=history,
            active_deps=active_deps,
            handler=handler,
            ask_ollama_fn=ask_ollama_fn,
            persona_filter_fn=persona_filter_fn,
            memory_context=memory_context,
            handled_intents=handled_intents,
            exec_path=exec_path,
        )

        if is_conf:
            plan_steps[i]["status"] = "waiting_for_confirmation"
            paused_reply = f"Step {i+1} requires confirmation: {step_reply}\nSequence paused. Say 'confirm' to proceed or 'cancel' to abort."
            return None, None, True, paused_reply

        if failure_reason:
            plan_steps[i]["status"] = "failed"
            return i + 1, failure_reason, False, None

        plan_steps[i]["status"] = "completed"
        executed_results.append(step_reply)

    return None, None, False, None


async def _broadcast_multi_clause_result(
    reply: str,
    session_id: str,
    request: Any,
    exec_path: Any,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> TurnResult:
    """Helper to broadcast assistant reply and return TurnResult."""
    timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
    if not getattr(request, "skip_user_save", False):
        save_message(session_id, "user", request.message)
        await manager.broadcast({
            "type": "message", "role": "user", "content": request.message,
            "session_id": session_id, "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        })
    save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    await manager.broadcast({
        "type": "message", "role": "assistant", "content": reply,
        "session_id": session_id, "timestamp": now,
        "timings": timings, "trace_id": trace_id,
    })
    return TurnResult(
        response=reply, session_id=session_id, timestamp=now,
        intent="MULTI_CLAUSE", execution_path=exec_path, timings=timings, trace_id=trace_id,
    )


async def _resume_pending_multi_clause(
    _pending_mc: dict,
    session_id: str,
    active_deps: Any,
    handler_fn: Any,
    ask_ollama_fn: Any,
    persona_filter_fn: Any,
    memory_context: Any,
    handled_intents: set,
    exec_path: Any,
) -> str:
    """Execute confirmed pending multi-clause step and continue sequence."""
    plan_steps = _pending_mc.get("plan_steps", [])
    executed_results = list(_pending_mc.get("executed_results", []))
    curr_idx = _pending_mc.get("current_index", 0)
    seq_constraints = _pending_mc.get("constraints", [])
    clauses = _pending_mc.get("clauses", [])

    target_cid = _pending_mc.get("confirmation_id")
    if target_cid:
        target_pc = permission_manager.get_pending(target_cid)
        if target_pc:
            permission_manager.resolve_confirmation(target_cid, True)
            try:
                await tool_registry.run_tool(target_pc.tool_name, target_pc.args, broadcast=manager.broadcast, auto_approved=True)
            except Exception as e:
                logger.error(f"[multi_clause] Error auto-running approved tool: {e}")

    if curr_idx < len(plan_steps):
        plan_steps[curr_idx]["status"] = "completed"
    executed_results.append(f"Confirmed and executed: {clauses[curr_idx] if curr_idx < len(clauses) else 'step'}")

    terminal_tools.reset_last_result()
    _ci = active_deps.get_classify_intent()
    handler = active_deps.get_handle_phase3_intent(handler_fn)

    steps_to_run = []
    for i in range(curr_idx + 1, len(clauses)):
        c = clauses[i]
        c_res = _ci(c)
        c_routed = route_intent(c_res)
        steps_to_run.append((i, c, c_res, c_routed))

    failed_step, failure_reason, paused_again, paused_reply = await execute_multi_clause_steps(
        steps_to_run=steps_to_run,
        plan_steps=plan_steps,
        executed_results=executed_results,
        seq_constraints=seq_constraints,
        session_id=session_id,
        history=[],
        active_deps=active_deps,
        handler=handler,
        ask_ollama_fn=ask_ollama_fn,
        persona_filter_fn=persona_filter_fn,
        memory_context=memory_context,
        handled_intents=handled_intents,
        exec_path=exec_path,
    )

    if paused_again:
        pending_c_list = permission_manager.list_pending()
        conf_id = pending_c_list[-1].id if pending_c_list else None
        _pending_mc["current_index"] = steps_to_run[0][0] if steps_to_run else curr_idx
        _pending_mc["executed_results"] = executed_results
        _pending_mc["plan_steps"] = plan_steps
        _pending_mc["confirmation_id"] = conf_id
        _pending_mc["created_at"] = time.time()
        session_context.set_pending_multi_clause(session_id, _pending_mc)
        return paused_reply

    session_context.clear_pending_multi_clause(session_id)
    if failed_step is not None:
        for rem_idx in range(failed_step, len(plan_steps)):
            plan_steps[rem_idx]["status"] = "not_run"
    return build_multi_clause_report(plan_steps, failed_step, failure_reason, executed_results)


async def handle_pending_multi_clause(
    request: Any,
    session_id: str,
    exec_path: Any,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    active_deps: Any,
    handler_fn: Any,
    ask_ollama_fn: Any,
    persona_filter_fn: Any,
    memory_context: Any,
    handled_intents: set,
) -> Optional[Any]:
    """Handle resumption or cancellation of a pending multi-clause execution."""
    _pending_mc = session_context.get_pending_multi_clause(session_id, max_age_seconds=None)
    if not _pending_mc:
        return None

    created_at = _pending_mc.get("created_at", 0)
    if time.time() - created_at > 300.0:
        session_context.clear_pending_multi_clause(session_id)
        reply = "Multi-clause confirmation request has expired (exceeded 5 minutes). Please re-issue your command."
        return await _broadcast_multi_clause_result(reply, session_id, request, exec_path, timings, trace_id, t_chat_start)

    _lower_msg = request.message.strip().lower()
    if _lower_msg in ("confirm", "approve", "yes", "proceed", "yes, proceed", "confirm step", "approve all", "yes please"):
        reply = await _resume_pending_multi_clause(
            _pending_mc=_pending_mc,
            session_id=session_id,
            active_deps=active_deps,
            handler_fn=handler_fn,
            ask_ollama_fn=ask_ollama_fn,
            persona_filter_fn=persona_filter_fn,
            memory_context=memory_context,
            handled_intents=handled_intents,
            exec_path=exec_path,
        )
        timings["plan_steps"] = _pending_mc.get("plan_steps", [])
        return await _broadcast_multi_clause_result(reply, session_id, request, exec_path, timings, trace_id, t_chat_start)

    elif _lower_msg in ("cancel", "deny", "no", "reject", "never mind", "stop", "abort"):
        curr_idx = _pending_mc.get("current_index", 0)
        target_cid = _pending_mc.get("confirmation_id")
        if target_cid:
            permission_manager.resolve_confirmation(target_cid, False)
        session_context.clear_pending_multi_clause(session_id)
        reply = f"Sequence cancelled at step {curr_idx + 1}. Remaining steps not run."
        return await _broadcast_multi_clause_result(reply, session_id, request, exec_path, timings, trace_id, t_chat_start)

    return None


def _parse_and_validate_action_clauses(
    effective_message: str,
) -> tuple[Optional[str], list[str], list[dict[str, str]]]:
    """Parse message into action clauses and sequence constraints.
    Returns (error_reply, action_clauses, seq_constraints).
    """
    cleaned_mc_text, seq_constraints = extract_negative_constraints(effective_message)
    raw_clauses = split_clauses(cleaned_mc_text)
    action_clauses = [c for c in raw_clauses if c.strip() and not is_pure_negative_constraint(c)]

    ambiguous_clauses = [c for c in action_clauses if is_ambiguous_clause(c)]
    if ambiguous_clauses:
        reply = f"The step '{ambiguous_clauses[0]}' is ambiguous. Please clarify what action or command you want me to execute."
        return reply, [], []

    if not (2 <= len(action_clauses) <= 5 and all(check_clause_action_verb(c) for c in action_clauses)):
        return None, [], []

    return None, action_clauses, seq_constraints


async def handle_initial_multi_clause(
    effective_message: str,
    request: Any,
    session_id: str,
    exec_path: Any,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    history: list,
    active_deps: Any,
    handler_fn: Any,
    ask_ollama_fn: Any,
    persona_filter_fn: Any,
    memory_context: Any,
    handled_intents: set,
) -> Optional[Any]:
    """Handle parsing and sequential execution of a new multi-clause request."""
    err_reply, action_clauses, seq_constraints = _parse_and_validate_action_clauses(effective_message)
    if err_reply:
        return await _broadcast_multi_clause_result(err_reply, session_id, request, exec_path, timings, trace_id, t_chat_start)
    if not action_clauses:
        return None

    _ci_mc = active_deps.get_classify_intent()
    classified_steps = []
    for c in action_clauses:
        c_res = _ci_mc(c)
        c_routed = route_intent(c_res)
        classified_steps.append((c, c_res, c_routed))
    if len(classified_steps) < 2:
        return None

    plan_steps = [
        {"step": idx + 1, "clause": c, "intent": c_routed.value, "status": "pending"}
        for idx, (c, c_res, c_routed) in enumerate(classified_steps)
    ]
    timings["plan_steps"] = plan_steps
    executed_results = []
    terminal_tools.reset_last_result()
    handler = active_deps.get_handle_phase3_intent(handler_fn)

    steps_to_run = [(idx, c, c_res, c_routed) for idx, (c, c_res, c_routed) in enumerate(classified_steps)]
    history_ctx = history[:-1] if not getattr(request, "skip_user_save", False) else history

    failed_step, failure_reason, paused_for_approval, paused_reply = await execute_multi_clause_steps(
        steps_to_run=steps_to_run,
        plan_steps=plan_steps,
        executed_results=executed_results,
        seq_constraints=seq_constraints,
        session_id=session_id,
        history=history_ctx,
        active_deps=active_deps,
        handler=handler,
        ask_ollama_fn=ask_ollama_fn,
        persona_filter_fn=persona_filter_fn,
        memory_context=memory_context,
        handled_intents=handled_intents,
        exec_path=exec_path,
    )

    if paused_for_approval:
        pending_c_list = permission_manager.list_pending()
        conf_id = pending_c_list[-1].id if pending_c_list else None
        curr_idx = next((i for i, s in enumerate(plan_steps) if s["status"] == "waiting_for_confirmation"), 0)
        pending_state = {
            "clauses": [cs[0] for cs in classified_steps],
            "plan_steps": plan_steps,
            "current_index": curr_idx,
            "executed_results": executed_results,
            "constraints": seq_constraints,
            "step_reply": paused_reply,
            "confirmation_id": conf_id,
            "created_at": time.time(),
        }
        session_context.set_pending_multi_clause(session_id, pending_state)
        return await _broadcast_multi_clause_result(paused_reply, session_id, request, exec_path, timings, trace_id, t_chat_start)

    if failed_step is not None:
        for rem_idx in range(failed_step, len(plan_steps)):
            plan_steps[rem_idx]["status"] = "not_run"

    reply = build_multi_clause_report(plan_steps, failed_step, failure_reason, executed_results)
    return await _broadcast_multi_clause_result(reply, session_id, request, exec_path, timings, trace_id, t_chat_start)

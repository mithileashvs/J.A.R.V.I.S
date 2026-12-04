"""
app/pipeline.py - Core Turn Pipeline and Execution Routing.
Extracts run_turn, _handle_phase3_intent, _stream_tokens_async, and related models/helpers.
"""

import os
import sys
import re
import time
import shlex
import base64
import asyncio
import threading
import uuid
import pytz
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Callable, Awaitable, AsyncGenerator
from dataclasses import dataclass, field
from enum import Enum
import logging
from pydantic import BaseModel, Field
import ollama
if hasattr(ollama, "_client") and hasattr(ollama._client, "_client"):
    import httpx
    ollama._client._client.timeout = httpx.Timeout(timeout=60.0, connect=5.0)

from reasoning_sanitizer import strip_reasoning_traces
from app.ai.persona import say, persona_filter
from app.ws.manager import manager
from app.core.state import state_manager, JarvisState

try:
    import app.config as config
    from app.config import TEXT_MODEL, VISION_MODEL
except ImportError:
    TEXT_MODEL = "qwen2.5:3b"
    VISION_MODEL = ""

OLLAMA_MODEL = TEXT_MODEL

try:
    from app.memory import (
        save_message,
        get_history,
        log_event,
        get_recent_events,
        clear_events,
    )
except ImportError:
    from memory import (
        save_message,
        get_history,
        log_event,
        get_recent_events,
        clear_events,
    )

try:
    from app.tools.permissions import permission_manager
    from app.tools.tool_registry import tool_registry
except ImportError:
    from permissions import permission_manager
    from tool_registry import tool_registry

try:
    from app.memory.unified_memory import classify_memory_subcategory
except ImportError:
    from unified_memory import classify_memory_subcategory

from intent_router import classify as classify_intent, route_intent, Intent
import model_selector
from context_manager import context_manager
import debug_mode as debug_mode_module
import code_analysis
import document_intelligence
import terminal_tools
import git_tools
import reminders
import system_health
import proactive_engine
import context_engine
import research_engine
try:
    from app.projects import tasks, notifications
except ImportError:
    try:
        from automation import tasks, notifications
    except ImportError:
        import tasks, notifications
import project_detector as _pd

from core import session_context
from core import llm_orchestrator
from core import task_planner
from core.reference_resolver import resolve as resolve_reference
from core import entity_resolver
from assistants import cse_assistant, study_assistant, hackathon_assistant, developer_assistant
from workflow_engine import workflow_engine, WorkflowStatus, is_active as _workflow_is_active
import workflows  # noqa: F401
from project_health import project_health_monitor
from suggestion_engine import suggestion_engine

logger = logging.getLogger("jarvis-pipeline")
_WINDOWS = sys.platform.startswith("win")

# ── Attachment Cache (Section 3 + 10 + 14) ─────────────────
# In-memory, per-session cache of the most recently uploaded
# image/file for THIS process's lifetime. This is what lets a
# follow-up like "what's wrong with it?" or "find the problem" (no new
# upload attached) resolve against the screenshot/code the user sent a
# turn or two ago, and what lets a code file + an error screenshot
# uploaded in separate messages be combined for Section 14's combined
# debugging. Deliberately NOT persisted to jarvis_memory.db — raw image
# bytes don't belong in a text-message metadata column, and this is
# Re-export pure helpers from app.conversation.turn_helpers (Block B refactor)
from app.conversation.turn_helpers import (
    ATTACHMENT_TTL_SECONDS,
    _session_attachments,
    _attachments_lock,
    _remember_attachment,
    _attachment_replacement_note,
    _recall_attachment,
    _recall_documents,
    _STOPWORDS,
    _mentions_any,
    _extract_search_terms,
    ExecutionPath,
    _ADVANCED_PATTERNS,
    _STANDARD_MEMORY_PATTERNS,
    _DOC_REFERENCE_PATTERNS,
    determine_execution_path,
    _build_fast_system_prompt,
    should_reserve_long_generation,
    _build_system_prompt,
    _TOPIC_STRIP_RE,
    _APP_LAUNCH_PREFIX_RE,
    _APP_CLOSE_PREFIX_RE,
    _APP_LAUNCH_SUFFIX_RE,
    _VAGUE_TARGETS,
    _extract_app_name,
    _extract_close_app_name,
    _extract_topic,
    _format_activity_event,
    _extract_semantic_key,
)


def _ask_ollama_impl(
    user_message: str,
    history_msgs: list = [],
    model: Optional[str] = None,
    memory_context: Optional[Any] = None,
    execution_path: Optional[ExecutionPath] = None,
    num_predict: Optional[int] = None,
) -> str:
    path = execution_path or (
        ExecutionPath.STANDARD if (memory_context and getattr(memory_context, "text", ""))
        else determine_execution_path(user_message, has_attachments=False)
    )

    if path == ExecutionPath.FAST:
        sys_prompt = _build_fast_system_prompt()
        max_tokens = num_predict or 160
    else:
        # Centralized memory injection: use provided memory_context if available,
        # or assemble once if called standalone (e.g. from unit tests).
        if memory_context is None:
            try:
                from app.memory.unified_memory import unified_memory
                memory_context = unified_memory.assemble_context(user_message)
            except Exception:
                memory_context = None

        mem_text = memory_context.text if (memory_context and hasattr(memory_context, "text")) else ""
        sys_prompt = _build_system_prompt()
        if mem_text and "# Recalled Facts" not in sys_prompt:
            sys_prompt = f"{sys_prompt}\n\n{mem_text}"

        wants_depth = should_reserve_long_generation(user_message)
        max_tokens = num_predict or (1200 if wants_depth else 300)

    from app.ai.prompt_budget import fit_messages
    from app.ai.ollama_options import DEFAULT_NUM_CTX

    messages, budget_meta = fit_messages(
        system_prompt=sys_prompt,
        history=history_msgs,
        user_message=user_message,
        max_tokens=DEFAULT_NUM_CTX,
        reserved_for_generation=max_tokens,
    )

    if budget_meta.get("rejected"):
        from app.ai.llm_orchestrator import LLMResponse
        rejection_text = budget_meta.get(
            "rejection_message",
            "Your request is too large to process safely within the local context budget. Please break it into smaller steps.",
        )
        return LLMResponse(rejection_text, {
            "model_used": "system_guard",
            "fallback_used": False,
            "oversized_rejected": True,
            **budget_meta,
        })

    # Determine trusted local-only / privacy status (JAR-042 trusted policy gate)
    # Fail closed: if memory context contains text or items, it is local-only unless explicitly marked not private
    if memory_context is not None and (bool(getattr(memory_context, "text", "")) or bool(getattr(memory_context, "items", []))):
        is_mem_private = getattr(memory_context, "is_private", None)
        # True or unclassified (None / unknown) fails closed to local_only=True
        is_local_only = True if is_mem_private is not False else False
    else:
        is_local_only = False

    # Delegate to central robust response generation with thinking suppression and fallback
    from app.ai.llm_orchestrator import call_llm_with_fallback
    reply = call_llm_with_fallback(
        messages,
        model=model or TEXT_MODEL,
        temperature=0.7,
        num_predict=max_tokens,
        local_only=is_local_only,
    )
    if hasattr(reply, "meta") and isinstance(reply.meta, dict):
        reply.meta.update(budget_meta)
    return reply


from app.conversation.deps import Deps, get_default_deps
from app.conversation.meta_commands import dispatch_meta_command, META_COMMANDS
from app.conversation.handlers import HANDLERS
from app.conversation.handlers.git_handler import check_github_inspection
from app.conversation.handlers.tasks_handler import handle_tasks_turn
from app.conversation.handlers.notes_handler import handle_notes_turn
from app.conversation.handlers.documents_handler import handle_document_followup
from app.conversation.handlers.research_handler import handle_research_followup
from app.conversation.handlers.exam_handler import handle_study_session_input
from app.conversation.handlers.devenv_handler import handle_developer_investigation_followup
from app.voice.voice_gate_pipeline import check_voice_pre_routing, check_voice_post_classification
from app.conversation.multi_clause import handle_pending_multi_clause, handle_initial_multi_clause
# Multi-clause execution and exit code handling delegated to multi_clause (outcome.exit_code != 0)


def ask_ollama(
    user_message: str,
    history_msgs: list = [],
    model: Optional[str] = None,
    memory_context: Optional[Any] = None,
    execution_path: Optional[ExecutionPath] = None,
    num_predict: Optional[int] = None,
    deps: Optional[Deps] = None,
) -> str:
    active_deps = deps or get_default_deps()
    target = active_deps.get_ask_ollama(ask_ollama)
    if target is not None and target is not ask_ollama:
        try:
            return target(
                user_message,
                history_msgs,
                model,
                memory_context,
                execution_path,
                num_predict,
            )
        except TypeError:
            return target(user_message, history_msgs)
    return _ask_ollama_impl(
        user_message,
        history_msgs,
        model,
        memory_context,
        execution_path,
        num_predict,
    )


def ask_ollama_with_meta(
    user_message: str,
    history_msgs: list = [],
    model: Optional[str] = None,
    memory_context: Optional[Any] = None,
    execution_path: Optional[ExecutionPath] = None,
    num_predict: Optional[int] = None,
) -> tuple[str, dict]:
    reply = ask_ollama(
        user_message,
        history_msgs,
        model,
        memory_context,
        execution_path,
        num_predict,
    )
    meta = getattr(reply, "meta", {
        "model_used": model or TEXT_MODEL,
        "fallback_used": False,
        "retries": 0,
        "prompt_tokens_est": 0,
        "history_turns_used": 0,
    })
    return str(reply), meta



def ask_ollama_vision(
    user_message: str,
    images_b64: list[str],
    history_msgs: list = [],
    extra_text_context: Optional[str] = None,
) -> str:
    """
    Sends the user's text AND the actual image bytes to VISION_MODEL.
    This is the real analysis path — the model receives the image
    itself (as base64 in the `images` field Ollama's vision-capable
    models expect), not a filename, not OCR-only text, and no claim of
    having "looked" at anything is returned unless this actually ran.

    extra_text_context carries along source code (Section 14: combined
    image + code debugging) or other text the user attached in the
    same or a very recent turn, appended to the prompt so the model can
    connect what's visible in the image to the actual code.

    Raises RuntimeError if VISION_MODEL isn't configured — callers must
    surface that honestly (Section 8/25) rather than silently falling
    back to the text model and pretending to have seen the image.
    """
    if not VISION_MODEL:
        raise RuntimeError("no vision-capable model is configured")

    system_prompt = _build_system_prompt(
        "\nAn image has been attached to this message. Actually inspect it — "
        "describe only what is really visible (errors, UI elements, diagrams, "
        "text) rather than guessing. If code was also provided as text, connect "
        "what you see in the image to that code explicitly."
    )

    messages = [{"role": "system", "content": system_prompt}]
    for msg in history_msgs:
        if msg["role"] in ("user", "assistant"):
            messages.append({"role": msg["role"], "content": msg["content"]})

    content = user_message.strip() or "What do you see in this image? Analyze it."
    if extra_text_context:
        content = f"{content}\n\n--- Attached source code / text ---\n{extra_text_context}"

    messages.append({
        "role":    "user",
        "content": content,
        "images":  images_b64,
    })

    from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE
    from app.ai.llm_orchestrator import _chat_call
    vision_timeout = float(os.getenv("JARVIS_VISION_TIMEOUT_SECONDS", "120.0"))
    response = _chat_call(
        get_ollama_client(vision_timeout),
        model=VISION_MODEL,
        messages=messages,
        options=get_ollama_options("vision"),
        keep_alive=DEFAULT_KEEP_ALIVE,
        think=False,
    )
    return strip_reasoning_traces(response["message"]["content"])



class ChatRequest(BaseModel):
    message: str = Field(..., max_length=8000)
    session_id: Optional[str] = Field(default=None, max_length=128)
    user_id: Optional[str] = Field(default="default_user", max_length=128)
    principal_id: Optional[str] = Field(default=None, max_length=128)
    request_id: Optional[str] = Field(default=None, max_length=128)
    # Used by agent.py's backend_bridge_llm.py: a voice turn already
    # saves+broadcasts the user's utterance itself (the moment STT
    # finalizes it, before this request is even made)
    skip_user_save: bool = False


class ChatResponse(BaseModel):
    response:      str
    session_id:    str
    timestamp:     str
    timings:       Optional[dict] = None
    trace_id:      Optional[str] = None
    model_used:    Optional[str] = None
    fallback_used: Optional[bool] = None
    intent:        Optional[str] = None
    execution_path: Optional[str] = None
    requires_confirmation: Optional[bool] = False


from app.conversation.turn_context import TurnContext, TurnResult


async def _handle_destructive_file_ops(user_message: str, session_id: str) -> Optional[str]:
    """Check and execute natural-language destructive delete operations."""
    _destructive_match = re.search(
        r"\b(delete|remove|erase|clear out|wipe)\b.{0,40}\b(all|every)\b.{0,20}\b(files?|contents?|everything)\b",
        user_message, re.IGNORECASE,
    )
    if not _destructive_match:
        return None

    target_dir = _pd.extract_absolute_path(user_message)
    if not target_dir and re.search(r"\b(this|the)\s+(project|directory|folder)\b", user_message, re.IGNORECASE):
        ctx = context_manager.gather(session_id=session_id)
        target_dir = ctx.active_project_path
    if not target_dir:
        return (
            "That would delete files — specify the target directory: "
            "could you give me the exact directory?"
        )
    if not _pd.is_valid_project_directory(target_dir):
        return f"Cannot find '{target_dir}' as a real directory on this system — nothing deleted."

    if _WINDOWS:
        command = f'del /q /s "{os.path.join(target_dir, "*")}"'
    else:
        command = f'rm -rf {shlex.quote(os.path.join(target_dir, "*"))}'

    context_engine.context_engine.record_action(session_id, f"Destructive delete requested for {target_dir}")
    outcome = await tool_registry.run_tool(
        "run_terminal_command", {"command": command, "cwd": target_dir}, broadcast=manager.broadcast,
    )
    status = outcome.get("status")
    if status == "pending_confirmation":
        return f"This will permanently delete every file inside '{target_dir}' — {outcome.get('message')}"
    elif status == "blocked":
        return f"Cannot do that: {outcome.get('message')}"
    elif status == "ok":
        res = outcome["result"]
        if res.get("exit_code") not in (0, None):
            return (
                f"Attempted deletion but it did not complete cleanly "
                f"(exit code {res.get('exit_code')}): {res.get('stderr', '').strip() or 'no error output.'}"
            )
        return f"Deleted the contents of '{target_dir}'. ({res.get('stdout', '').strip() or 'No output.'})"
    return f"Could not carry that out: {outcome.get('message')}"


async def _handle_phase3_intent(
    routed: Intent,
    intent_result,
    user_message: str,
    session_id: str,
    memory_context: Optional[Any] = None,
) -> str:
    """Produces the chat reply for handled tool and subsystem intents."""
    is_system_mode = routed in (Intent.SYSTEM_SECURITY, Intent.SYSTEM_STORAGE)
    if is_system_mode:
        try:
            await manager.broadcast({"type": "active_mode", "mode": "SYSTEM"})
        except Exception:
            pass

    try:
        _github_res = await check_github_inspection(user_message, session_id)
        if _github_res is not None:
            return _github_res

        _destruct_res = await _handle_destructive_file_ops(user_message, session_id)
        if _destruct_res is not None:
            return _destruct_res

        if routed in HANDLERS:
            return await HANDLERS[routed](routed, intent_result, user_message, session_id, memory_context)

    except Exception as e:
        log_event("error", f"Phase 3 handler ({routed.value}) failed: {e}")
        await state_manager.set_error(manager.broadcast, detail=str(e))
        return say("err_generic", error="trouble completing task")
    finally:
        if is_system_mode:
            try:
                await manager.broadcast({"type": "active_mode", "mode": "ASSISTANT"})
            except Exception:
                pass

    return "Not sure how to handle that yet."


# ── WebSocket Voice Turn Lifecycle & Non-Blocking Token Streaming ──────────
class VoiceTurnState:
    """Manages active speech turn lifecycle, background generation worker, and cancellation flags."""
    def __init__(self, utterance_id: Any):
        self.utterance_id: int = utterance_id
        self.cancel_event: asyncio.Event = asyncio.Event()
        self.thread_stop_flag: threading.Event = threading.Event()
        self.task: Optional[asyncio.Task] = None
        self.active_generator: Any = None
        self.is_speaking: bool = False
        self.discard_chunks: bool = False
        self.stt_confidence: Optional[float] = None
        self.is_confirmed: bool = False

    def cancel(self):
        self.cancel_event.set()
        self.thread_stop_flag.set()
        self.discard_chunks = True
        if self.active_generator and hasattr(self.active_generator, "close"):
            try:
                self.active_generator.close()
            except Exception:
                pass
        if self.task and not self.task.done():
            self.task.cancel()


async def _stream_tokens_async(
    stream_messages: list,
    model: str,
    max_tokens: int,
    turn_state: VoiceTurnState,
    loop: asyncio.AbstractEventLoop,
    local_only: Optional[bool] = False,
    privacy_classification: Optional[str] = None,
) -> AsyncGenerator[str, None]:
    """
    Spawns blocking Ollama stream in a worker thread and yields tokens asynchronously via asyncio.Queue.
    Supports instant cancellation and closes generator within 300ms on cancel.
    """
    token_queue: asyncio.Queue = asyncio.Queue()

    def _worker():
        try:
            from app.ai.llm_orchestrator import stream_llm_tokens
            from app.ai.ollama_options import DEFAULT_KEEP_ALIVE
            gen = stream_llm_tokens(
                stream_messages,
                model=model,
                num_predict=max_tokens,
                keep_alive=DEFAULT_KEEP_ALIVE,
                local_only=local_only,
                privacy_classification=privacy_classification,
            )
            turn_state.active_generator = gen
            for token in gen:
                if turn_state.thread_stop_flag.is_set() or turn_state.cancel_event.is_set():
                    logger.info(f"[WS-VOICE] Generation stopped: turn {turn_state.utterance_id} cancelled mid-stream.")
                    if hasattr(gen, "close"):
                        try:
                            gen.close()
                        except Exception:
                            pass
                    break
                loop.call_soon_threadsafe(token_queue.put_nowait, token)
        except Exception as e:
            logger.warning(f"[WS-VOICE] Stream worker exception: {e}")
        finally:
            if turn_state.active_generator and hasattr(turn_state.active_generator, "close"):
                try:
                    turn_state.active_generator.close()
                except Exception:
                    pass
            loop.call_soon_threadsafe(token_queue.put_nowait, None)

    worker_fut = loop.run_in_executor(None, _worker)

    try:
        cancel_task = asyncio.create_task(turn_state.cancel_event.wait())
        while True:
            if turn_state.cancel_event.is_set():
                break
            get_task = asyncio.create_task(token_queue.get())
            done, _ = await asyncio.wait(
                (get_task, cancel_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done or turn_state.cancel_event.is_set():
                if not get_task.done():
                    get_task.cancel()
                break
            token = get_task.result()
            if token is None:
                break
            yield token
    finally:
        if "cancel_task" in locals() and not cancel_task.done():
            cancel_task.cancel()
        turn_state.thread_stop_flag.set()
        if turn_state.active_generator and hasattr(turn_state.active_generator, "close"):
            try:
                turn_state.active_generator.close()
            except Exception:
                pass
        try:
            await asyncio.wait_for(asyncio.wrap_future(worker_fut), timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError, Exception) as join_err:
            logger.debug(f"[WS-VOICE] Worker cleanup notice: {join_err}")




HANDLED_INTENTS = (
    Intent.DEBUG, Intent.CODE_ANALYSIS, Intent.CODE_EXPLANATION, Intent.TERMINAL,
    Intent.SCREEN_ANALYSIS, Intent.GIT,
    Intent.DSA, Intent.STUDY, Intent.INTERVIEW, Intent.PLANNING,
    Intent.HACKATHON, Intent.DEVELOPER_MODE, Intent.PROJECT_ANALYSIS,
    Intent.SYSTEM_SECURITY, Intent.SYSTEM_STORAGE,
    Intent.SYSTEM_MONITOR, Intent.PROJECT_MEMORY, Intent.FILE_OPERATION,
    Intent.APP_LAUNCH, Intent.APP_CLOSE, Intent.WEB_SEARCH,
    Intent.CODE_GENERATION,
    Intent.REMINDER,
    Intent.RESEARCH,
)
_HANDLED_INTENTS = HANDLED_INTENTS

# ── Deterministic Pleasantry Vocabulary ─────────────────────────────────────
_THANKS_PHRASES = {
    "thank you", "thanks", "thank you very much", "thanks a lot",
    "thanks for the help", "thanks for helping",
}
_BYE_PHRASES = {
    "bye", "goodbye", "bye bye", "see you", "see ya", "good night",
}
_ACTION_INTENTS = {
    Intent.APP_LAUNCH, Intent.APP_CLOSE, Intent.FILE_OPERATION,
    Intent.TERMINAL, Intent.SYSTEM_SECURITY, Intent.SYSTEM_STORAGE,
}
DETERMINISTIC_SYSTEM_INTENTS = {
    Intent.TERMINAL,
    Intent.GIT,
    Intent.SYSTEM_SECURITY,
    Intent.SYSTEM_STORAGE,
    Intent.SYSTEM_MONITOR,
    Intent.APP_LAUNCH,
    Intent.APP_CLOSE,
    Intent.SCREEN_ANALYSIS,
}


async def _resolve_turn_context(
    request: ChatRequest,
    session_id: str,
    timings: dict,
    t_chat_start: float,
    trace_id: str,
) -> tuple[Optional[TurnResult], str, list, Any]:
    """Resolve contextual references in user request against prior history."""
    prior_history = get_history(session_id, limit=20)
    t_ref_start = time.perf_counter()
    active_docs = _recall_documents(session_id)
    _sess_state = session_context.get_session_state(session_id) if session_id else None
    _proj_ctx = {
        "active_project_path": context_manager.get_active_project_path(session_id=session_id),
        "other_project_path": context_manager.get_previous_project_path(session_id=session_id),
    }
    resolved_reference = resolve_reference(
        request.message,
        prior_history if prior_history else [],
        active_documents=active_docs,
        session_context_state=_sess_state,
        project_context=_proj_ctx,
    )
    timings["context_resolution_ms"] = round((time.perf_counter() - t_ref_start) * 1000, 2)

    if resolved_reference.was_referential and resolved_reference.confidence == 0.0 and resolved_reference.clarification_prompt:
        clarification_reply = resolved_reference.clarification_prompt
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        if not request.skip_user_save:
            save_message(session_id, "user", request.message)
            await manager.broadcast({
                "type": "message", "role": "user", "content": request.message,
                "session_id": session_id, "timestamp": now,
            })
        save_message(session_id, "assistant", clarification_reply, metadata={"clarification": True, "trace_id": trace_id})
        await manager.broadcast({
            "type": "message", "role": "assistant", "content": clarification_reply,
            "session_id": session_id, "timestamp": now,
            "timings": timings, "trace_id": trace_id,
        })
        return TurnResult(
            response=clarification_reply, session_id=session_id,
            timestamp=now, timings=timings, trace_id=trace_id,
        ), "", prior_history, resolved_reference

    effective_message = (
        resolved_reference.resolved_message
        if resolved_reference.was_referential and resolved_reference.confidence > 0
        else request.message
    )
    return None, effective_message, prior_history, resolved_reference


async def _check_turn_pleasantries(
    request: ChatRequest,
    effective_message: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Check and answer deterministic pleasantry fast-paths (<1ms, 0 LLM calls)."""
    _clean_msg = re.sub(r"[^\w\s]", "", effective_message.strip().lower())
    phrase_key = None
    if _clean_msg in _THANKS_PHRASES:
        phrase_key = "pleasantry_thanks"
    elif _clean_msg in _BYE_PHRASES:
        phrase_key = "pleasantry_bye"

    if phrase_key:
        reply = say(phrase_key, session_id=session_id)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        if not request.skip_user_save:
            save_message(session_id, "user", request.message)
        save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id, "pleasantry": True})
        if manager:
            await manager.broadcast({
                "type": "message", "role": "assistant", "content": reply,
                "session_id": session_id, "timestamp": now,
                "timings": timings, "trace_id": trace_id,
            })
        return TurnResult(
            response=reply, session_id=session_id, intent=Intent.GENERAL_CHAT,
            execution_path=ExecutionPath.FAST, timings=timings, trace_id=trace_id, timestamp=now,
        )
    return None


def _assemble_turn_memory(
    effective_message: str,
    session_id: str,
    user_id: str,
    timings: dict,
    has_active_docs: bool = False,
) -> tuple[ExecutionPath, Any, Any]:
    """Assemble or skip conversational memory according to Selective Memory Policy."""
    from app.conversation.intent_router import _fast_deterministic_classify
    from app.memory.unified_memory import unified_memory, MemoryContextResult

    exec_path = determine_execution_path(effective_message, has_attachments=has_active_docs)
    timings["execution_path"] = exec_path.value
    _fast_ci = _fast_deterministic_classify(effective_message)

    _is_det_cmd = (
        (_fast_ci is not None and _fast_ci.intent in DETERMINISTIC_SYSTEM_INTENTS)
        or effective_message.strip().lower().startswith(("git ", "pip ", "python ", "npm ", "npx ", "node ", "pytest ", "run `", "execute `"))
        or effective_message.strip().lower() in ("dir", "ls", "pwd", "pip list", "pip freeze", "pytest", "whoami")
    )
    _has_personal_context = bool(re.search(
        r"\b(my|me|i|we|our|project|decided|worked|prefer|preference|favorite|favourite|auth|login|todo|notes|yesterday|earlier|previous|fact|facts|telemetry|remember|recall|memory)\b",
        effective_message, re.IGNORECASE,
    ))
    _fast_type = (_fast_ci.raw or {}).get("fast_type") if _fast_ci else None
    _is_pure_conceptual = (
        _fast_type in ("conceptual_definition", "conceptual_comparison", "acknowledgment", "action_explanation", "pure_question")
        and not _has_personal_context
    )
    _skip_memory = _is_det_cmd or _is_pure_conceptual or (exec_path == ExecutionPath.FAST and not _has_personal_context)

    t_mem_start = time.perf_counter()
    if _skip_memory:
        memory_context = MemoryContextResult(
            text="", items=[], memories_considered=0, memories_selected=0,
            memory_context_tokens=0, relevance_score=0.0,
            retrieval_ms=0.0, injection_status="skipped",
        )
    else:
        try:
            memory_context = unified_memory.assemble_context(
                query=effective_message, session_id=session_id, user_id=user_id, max_tokens=500,
                intent=_fast_ci.intent if _fast_ci else None,
            )
        except Exception as e:
            logger.error(f"[chat] Memory retrieval error: {e}")
            memory_context = MemoryContextResult(
                text="", items=[], memories_considered=0, memories_selected=0,
                memory_context_tokens=0, relevance_score=0.0,
                retrieval_ms=round((time.perf_counter() - t_mem_start) * 1000, 2),
                injection_status="error",
            )

    timings["memory_retrieval_ms"] = memory_context.retrieval_ms
    timings["memories_considered"] = memory_context.memories_considered
    timings["memories_selected"] = memory_context.memories_selected
    timings["memory_context_tokens"] = memory_context.memory_context_tokens
    timings["memory_relevance_score"] = memory_context.relevance_score
    timings["memory_injection_status"] = memory_context.injection_status
    return exec_path, _fast_ci, memory_context


async def _check_turn_pending_confirmations(
    request: ChatRequest,
    session_id: str,
    exec_path: ExecutionPath,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    active_deps: Deps,
    memory_context: Any,
    user_id: str,
) -> Optional[TurnResult]:
    """Check pending multi-clause and forget/remember confirmation states."""
    from app.memory.unified_memory import unified_memory
    _pending_mc_res = await handle_pending_multi_clause(
        request=request, session_id=session_id, exec_path=exec_path,
        timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
        active_deps=active_deps, handler_fn=_handle_phase3_intent,
        ask_ollama_fn=ask_ollama, persona_filter_fn=persona_filter,
        memory_context=memory_context, handled_intents=_HANDLED_INTENTS,
    )
    if _pending_mc_res is not None:
        return _pending_mc_res

    _pending_forget = session_context.get_pending_forget(session_id)
    if _pending_forget:
        _lower_msg = request.message.strip().lower()
        if _lower_msg in ("confirm forget", "confirm", "yes", "yes, delete them", "yes delete them", "delete them", "yes please", "delete"):
            _mem_ids = _pending_forget.get("ids", [])
            _topic = _pending_forget.get("topic", "")
            _del_count = unified_memory.delete_memories_by_ids(_mem_ids, user_id=user_id)
            session_context.clear_pending_forget(session_id)
            reply = f"Done. Deleted {_del_count} memor{'y' if _del_count == 1 else 'ies'} about '{_topic}'."
            return await _broadcast_chat_response(reply, request, session_id, timings, trace_id, t_chat_start)
        elif _lower_msg in ("cancel", "no", "never mind", "nevermind", "don't", "dont", "stop"):
            _topic = _pending_forget.get("topic", "")
            session_context.clear_pending_forget(session_id)
            reply = f"Cancelled. Kept memories about '{_topic}'."
            return await _broadcast_chat_response(reply, request, session_id, timings, trace_id, t_chat_start)

    _forget_match = re.match(r"^(?:please\s+)?forget\s+(?:that\s+|about\s+)?(.+)$", request.message.strip(), re.IGNORECASE)
    if _forget_match:
        _topic = _forget_match.group(1).strip()
        _matches = unified_memory.search_memories(query=_topic, user_id=user_id, limit=10)
        if not _matches:
            reply = f"I don't have any memories saved about '{_topic}'."
        else:
            session_context.set_pending_forget(session_id, {"ids": [m.id for m in _matches], "topic": _topic, "created_at": time.time()})
            _flines = [f"I found {len(_matches)} matching memor{'y' if len(_matches) == 1 else 'ies'}:"]
            for _m in _matches:
                _sub = _m.subcategory or _m.metadata.get("subcategory", _m.category)
                _flines.append(f"- [{_sub}] {_m.content}")
            _flines.append("Say 'confirm forget' to delete, or 'cancel' to keep.")
            reply = "\n".join(_flines)
        return await _broadcast_chat_response(reply, request, session_id, timings, trace_id, t_chat_start)

    return await handle_notes_turn(
        raw_message=request.message, session_id=session_id, user_id=user_id,
        timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
        skip_user_save=request.skip_user_save,
    )


async def _record_user_turn(
    request: ChatRequest,
    effective_message: str,
    resolved_reference: Any,
    prior_history: list,
    session_id: str,
) -> list:
    """Record user message to store and assemble in-memory history."""
    ref_metadata = {
        "raw_message": request.message,
        "effective_message": effective_message,
        "resolved_entity": resolved_reference.resolved_entity,
        "was_referential": resolved_reference.was_referential,
        "confidence": resolved_reference.confidence,
    }
    if not request.skip_user_save:
        save_message(session_id, "user", request.message, metadata=ref_metadata)
        if manager:
            await manager.broadcast({
                "type": "message", "role": "user", "content": request.message,
                "session_id": session_id,
                "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
            })

    history = list(prior_history or []) + [{"role": "user", "content": request.message}]
    _explicit_project_path = context_manager.set_active_project_from_text(request.message, session_id=session_id)
    if _explicit_project_path:
        log_event("active_project_set", f"Active project set from message: {_explicit_project_path}")
    return history


async def _handle_attachment_followup(
    request: ChatRequest,
    effective_message: str,
    session_id: str,
    history: list,
    memory_context: Any,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Handle follow-up queries referencing cached images or documents."""
    cached_image = _recall_attachment(session_id, "image")
    cached_doc = _recall_attachment(session_id, "document")
    cached_docs = _recall_documents(session_id)

    entity = entity_resolver.resolve(effective_message, {
        entity_resolver.IMAGE: cached_image,
        entity_resolver.DOCUMENT: cached_doc,
        entity_resolver.FILE: cached_doc,
    })
    if entity.ambiguous_types:
        log_event("entity_ambiguous", f"{effective_message[:40]!r}: {entity.reason}")

    if cached_image and entity.entity_type == entity_resolver.IMAGE:
        await state_manager.set_state(JarvisState.THINKING, manager.broadcast, detail="Re-inspecting the image...")
        extra_context = None
        if cached_doc and _mentions_any(effective_message, ("code", "debug", "bug", "error", "fix")):
            extra_context = f"File: {cached_doc['filename']}\n{cached_doc['text']}"
        try:
            t_model_start = time.perf_counter()
            reply = await asyncio.to_thread(
                ask_ollama_vision, request.message, [cached_image["base64_data"]],
                history[:-1] if history else [], extra_context,
            )
            timings["model_inference_ms"] = round((time.perf_counter() - t_model_start) * 1000, 2)
        except Exception as e:
            log_event("error", f"Vision follow-up failed: {e}")
            reply = say("err_image_failed", error=str(e))
        finally:
            await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)
        return await _broadcast_chat_response(reply, request, session_id, timings, trace_id, t_chat_start)

    return await handle_document_followup(
        raw_message=request.message, effective_message=effective_message, session_id=session_id,
        cached_doc=cached_doc, cached_docs=cached_docs, entity=entity, history=history,
        memory_context=memory_context, timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
        ask_ollama_fn=ask_ollama,
    )


async def _resolve_pending_reminder(
    pending_rem: dict,
    effective_message: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Resolve pending reminder text or due time deterministically."""
    sc = session_context
    _lower = effective_message.strip().lower()
    if _lower in ("cancel", "stop", "abort", "never mind", "nevermind", "no"):
        sc.clear_pending_reminder(session_id)
        reply = say("action_cancelled")
        save_message(session_id, "assistant", reply)
        return TurnResult(response=reply, session_id=session_id, timestamp=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())

    waiting_for = pending_rem.get("waiting_for")
    if waiting_for == "text":
        _is_command = effective_message.startswith("/") or _lower.startswith(("git ", "pip ", "python ", "npm ", "run ", "test "))
        if not _is_command:
            clean_text = reminders.extract_reminder_text(effective_message) or effective_message.strip()
            clean_text = re.sub(r"^\s*(to|for|that)\b\s*", "", clean_text, flags=re.IGNORECASE).strip()
            if clean_text:
                due_iso = pending_rem.get("due_at")
                due_dt = datetime.fromisoformat(due_iso) if due_iso else None
                if due_dt:
                    sc.clear_pending_reminder(session_id)
                    created = await asyncio.to_thread(reminders.create_reminder, session_id, clean_text, due_dt)
                    context_engine.context_engine.record_action(session_id, f"Created a reminder: {clean_text}")
                    reply = say("reminder_created", text=clean_text, when=reminders.format_due_local(created['due_at']))
                    return await _save_and_return_assistant_turn(reply, session_id, timings, trace_id, t_chat_start)
        else:
            sc.clear_pending_reminder(session_id)
    elif waiting_for == "time":
        parsed_time = reminders.parse_due_time(effective_message)
        if parsed_time is not None:
            rem_text = pending_rem.get("text") or "Reminder"
            sc.clear_pending_reminder(session_id)
            created = await asyncio.to_thread(reminders.create_reminder, session_id, rem_text, parsed_time)
            context_engine.context_engine.record_action(session_id, f"Created a reminder: {rem_text}")
            reply = say("reminder_created", text=rem_text, when=reminders.format_due_local(created['due_at']))
            return await _save_and_return_assistant_turn(reply, session_id, timings, trace_id, t_chat_start)
        else:
            if effective_message.startswith("/") or _lower.startswith(("git ", "pip ", "python ", "npm ", "run ", "test ")):
                sc.clear_pending_reminder(session_id)
            else:
                reply = say("reminder_time_unclear")
                return await _save_and_return_assistant_turn(reply, session_id, timings, trace_id, t_chat_start)
    return None


async def _handle_context_and_meta(
    request: ChatRequest,
    effective_message: str,
    session_id: str,
    exec_path: ExecutionPath,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    active_deps: Deps,
) -> tuple[Optional[TurnResult], Any, Any]:
    """Gather environment context, resolve pronouns, and handle meta commands."""
    cached_image = _recall_attachment(session_id, "image")
    cached_doc = _recall_attachment(session_id, "document")
    current_context = context_engine.context_engine.gather(
        session_id, active_attachment=(cached_image or cached_doc or {}).get("filename"),
    )
    context_reference = context_engine.context_engine.resolve(effective_message, current_context)

    if context_reference.was_referential:
        if context_reference.resolved_kind == "project" and current_context.ambiguous_projects:
            reply = (
                f"I can see {len(current_context.ambiguous_projects)} projects matching "
                f"'{current_context.project_name}'. Which one did you mean: "
                f"{', '.join(current_context.ambiguous_projects)}?"
            )
            res = await _broadcast_chat_response(reply, request, session_id, timings, trace_id, t_chat_start)
            return res, current_context, context_reference

    _lower = effective_message.strip().lower().rstrip(".!?")
    _meta_res = await dispatch_meta_command(
        lower_message=_lower,
        session_id=session_id,
        exec_path=exec_path,
        timings=timings,
        trace_id=trace_id,
        deps=active_deps,
    )
    if _meta_res is not None:
        return _meta_res, current_context, context_reference

    pending_rem = session_context.get_pending_reminder(session_id)
    if pending_rem is not None:
        rem_res = await _resolve_pending_reminder(
            pending_rem, effective_message, session_id, timings, trace_id, t_chat_start
        )
        if rem_res is not None:
            return rem_res, current_context, context_reference

    return None, current_context, context_reference


def _apply_deterministic_intent_overrides(
    effective_message: str,
    routed: Intent,
    current_context: Any,
    context_reference: Any,
) -> Intent:
    """Apply high-priority deterministic domain keyword overrides."""
    if context_reference.wants_screen and context_reference.resolved_kind in (None, "screen") and routed != Intent.SCREEN_ANALYSIS:
        routed = Intent.SCREEN_ANALYSIS
    if git_tools.extract_github_repo(effective_message):
        routed = Intent.GIT
    elif re.search(r"\b(delete|remove|erase|clear out|wipe)\b.{0,40}\b(all|every)\b.{0,20}\b(files?|contents?|everything)\b", effective_message, re.IGNORECASE):
        routed = Intent.FILE_OPERATION
    elif re.search(
        r"\bremind(?:s|ed|ing)?\s+me\b|\breminders?\b|\bsnooze\b|\bdismiss(?:\s+(?:that|the\s+reminder|the\s+timer|it|all))?\b|"
        r"\b(?:set\s+(?:a\s+)?timer|create\s+(?:a\s+)?timer|timer\s+for|cancel\s+(?:the\s+)?timer|stop\s+(?:the\s+)?timer)\b",
        effective_message, re.IGNORECASE,
    ):
        routed = Intent.REMINDER
    elif (
        re.search(r"\b(write|implement|create|code me|give me|generate)\b", effective_message, re.IGNORECASE)
        and re.search(
            r"\b(a |an )?(function|program|programme|script|algorithm|class|method|subroutine)\b|"
            r"\b(c\+\+|cpp|python|java(?!script)|javascript|\bjs\b|c#|csharp|golang|\bgo\b|rust|ruby|php|typescript|\bts\b|kotlin|swift|html|css|bash|\bsql\b)\b",
            effective_message, re.IGNORECASE,
        )
        and not re.search(
            r"\b(this file|my code|this code|the error|debug|explain|this bug|fix (it|this|my)|why (is|isn't|doesn't)|save|run it|run this|run the|execute|test it)\b",
            effective_message, re.IGNORECASE,
        )
    ):
        routed = Intent.CODE_GENERATION

    _vague_result_check = bool(re.search(r"^\s*(is it done\??|any threats\??|did it finish\??|what(?:'s| is| was) the result\??|what happened\??)\s*$", effective_message.strip(), re.IGNORECASE))
    if _vague_result_check and routed not in (Intent.SYSTEM_SECURITY,):
        _recent_desc = (current_context.recent_action or {}).get("description", "").lower() if current_context.recent_action else ""
        if "security scan" in _recent_desc or "security status" in _recent_desc:
            routed = Intent.SYSTEM_SECURITY
    return routed


async def _check_turn_continuities(
    routed: Intent,
    effective_message: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> Optional[TurnResult]:
    """Check multi-turn workflows and assistants in progress."""
    _study_input_res = await handle_study_session_input(
        routed=routed, effective_message=effective_message, session_id=session_id,
        timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
    )
    if _study_input_res is not None:
        return _study_input_res

    _dev_res = await handle_developer_investigation_followup(
        effective_message=effective_message, session_id=session_id,
        timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
    )
    if _dev_res is not None:
        return _dev_res

    _research_res = await handle_research_followup(
        effective_message=effective_message, session_id=session_id,
        timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
    )
    if _research_res is not None:
        return _research_res

    return await handle_tasks_turn(
        effective_message=effective_message, session_id=session_id,
        timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
    )


async def _classify_and_route_turn(
    request: ChatRequest,
    effective_message: str,
    session_id: str,
    exec_path: ExecutionPath,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    history: list,
    active_deps: Deps,
    memory_context: Any,
    fast_ci: Any,
    current_context: Any,
    context_reference: Any,
) -> tuple[Optional[TurnResult], Any, Intent]:
    """Classify intent, handle task continuities, and apply domain overrides."""
    _mc_res = await handle_initial_multi_clause(
        effective_message=effective_message, request=request, session_id=session_id,
        exec_path=exec_path, timings=timings, trace_id=trace_id, t_chat_start=t_chat_start,
        history=history, active_deps=active_deps, handler_fn=_handle_phase3_intent,
        ask_ollama_fn=ask_ollama, persona_filter_fn=persona_filter,
        memory_context=memory_context, handled_intents=_HANDLED_INTENTS,
    )
    if _mc_res is not None:
        return _mc_res, None, Intent.GENERAL_CHAT

    t_intent_start = time.perf_counter()
    if fast_ci is not None and not (effective_message.endswith("]") and "[context:" in effective_message):
        intent_result = fast_ci
    else:
        _ci = active_deps.get_classify_intent()
        intent_result = await asyncio.to_thread(_ci, effective_message)
    if getattr(intent_result, "structured", None) is None:
        try:
            from app.conversation.intent_router import analyze_structured_intent
            intent_result.structured = analyze_structured_intent(effective_message, intent_result)
        except Exception:
            pass
    routed = route_intent(intent_result)
    timings["intent_classification_ms"] = round((time.perf_counter() - t_intent_start) * 1000, 2)

    cont_res = await _check_turn_continuities(routed, effective_message, session_id, timings, trace_id, t_chat_start)
    if cont_res is not None:
        return cont_res, intent_result, routed

    routed = _apply_deterministic_intent_overrides(effective_message, routed, current_context, context_reference)
    log_event("intent_classified", f"'{request.message[:40]}...' -> {intent_result.intent.value} (confidence={intent_result.confidence:.2f}, routed={routed.value})")
    return None, intent_result, routed


async def _stream_llm_response(
    selected_model: str,
    exec_path: ExecutionPath,
    memory_context: Any,
    session_id: str,
    effective_message: str,
    token_sink: Callable[[str], Awaitable[None]],
    turn_state: Optional[VoiceTurnState],
    timings: dict,
    preloaded_history: Optional[list] = None,
) -> str:
    """Stream LLM response tokens directly to token_sink."""
    if exec_path == ExecutionPath.FAST:
        sys_prompt = _build_fast_system_prompt()
        max_tokens = 160
    else:
        sys_prompt = _build_system_prompt()
        if memory_context and memory_context.text:
            sys_prompt = f"{sys_prompt}\n\n{memory_context.text}"
        max_tokens = 300

    prior_msgs = preloaded_history[-4:] if preloaded_history is not None else get_history(session_id, limit=4)
    stream_messages = [{"role": "system", "content": sys_prompt}]
    for pm in prior_msgs:
        if pm.get("role") in ("user", "assistant"):
            stream_messages.append({"role": pm["role"], "content": pm.get("content", "")})
    stream_messages.append({"role": "user", "content": effective_message})

    t_model_start = time.perf_counter()
    tokens_accum = []
    active_ts = turn_state or VoiceTurnState(utterance_id=0)
    active_loop = asyncio.get_running_loop()

    if memory_context is not None and (bool(getattr(memory_context, "text", "")) or bool(getattr(memory_context, "items", []))):
        is_mem_private = getattr(memory_context, "is_private", None)
        is_local_only = True if is_mem_private is not False else False
        priv_cls = "PRIVATE" if is_local_only else "PUBLIC"
    else:
        is_local_only = False
        priv_cls = None

    import inspect as _inspect
    stream_kwargs: dict[str, Any] = {}
    try:
        st_target = getattr(_stream_tokens_async, "side_effect", None)
        st_inspect = st_target if callable(st_target) else _stream_tokens_async
        st_params = _inspect.signature(st_inspect).parameters
        has_varkw = any(p.kind == _inspect.Parameter.VAR_KEYWORD for p in st_params.values())
        if "local_only" in st_params or (has_varkw and not getattr(_inspect.unwrap(st_inspect), "__module__", "").startswith("unittest.mock")):
            stream_kwargs["local_only"] = is_local_only
        if "privacy_classification" in st_params or (has_varkw and not getattr(_inspect.unwrap(st_inspect), "__module__", "").startswith("unittest.mock")):
            stream_kwargs["privacy_classification"] = priv_cls
    except Exception:
        pass

    async for token in _stream_tokens_async(
        stream_messages, selected_model, max_tokens, active_ts, active_loop, **stream_kwargs,
    ):
        if active_ts.cancel_event.is_set():
            break
        tokens_accum.append(token)
        await token_sink(token)
    reply = persona_filter("".join(tokens_accum).strip())
    timings["model_inference_ms"] = round((time.perf_counter() - t_model_start) * 1000, 2)
    timings["model_used"] = selected_model
    timings["fallback_used"] = False
    return reply


async def _handle_ollama_execution_error(
    e: Exception,
    selected_model: str,
    routed: Intent,
    exec_path: ExecutionPath,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> TurnResult:
    """Format apology and return error TurnResult when Ollama execution fails."""
    err_str = str(e)
    log_event("error", f"Ollama error: {err_str}")
    err_lower = err_str.lower()
    if "connection" in err_lower or "failed to connect" in err_lower or "down" in err_lower or "connecterror" in type(e).__name__.lower():
        reply = say("err_llm_unreachable")
    elif "not found" in err_lower:
        reply = say("err_model_missing", model=selected_model)
    elif "timeout" in err_lower or "timed out" in err_lower:
        reply = say("err_timeout")
    else:
        reply = say("err_generic", error=err_str[:100])

    await state_manager.set_error(manager.broadcast, detail=err_str)
    timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
    timings["error_status"] = 503
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
    await manager.broadcast({
        "type": "message", "role": "assistant", "content": reply,
        "session_id": session_id, "timestamp": now,
        "timings": timings, "trace_id": trace_id,
    })
    return TurnResult(
        response=reply, session_id=session_id, intent=routed, execution_path=exec_path,
        timings=timings, trace_id=trace_id, timestamp=now, fallback_used=True,
    )


async def _execute_intent_or_llm(
    routed: Intent,
    intent_result: Any,
    effective_message: str,
    session_id: str,
    history: list,
    memory_context: Any,
    exec_path: ExecutionPath,
    active_deps: Deps,
    token_sink: Optional[Callable[[str], Awaitable[None]]],
    turn_state: Optional[VoiceTurnState],
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    request: ChatRequest,
) -> tuple[str, Optional[TurnResult]]:
    """Execute handled tool intent or invoke Ollama LLM."""
    structured = getattr(intent_result, "structured", None)
    constraints = list(getattr(structured, "constraints", []) or [])
    if constraints:
        timings["active_constraints"] = constraints

    # Enforce discussion-only safety: hypothetical / explanatory questions must not execute mutating or command intents
    if getattr(structured, "is_discussion_only", False) and routed in (
        Intent.TERMINAL, Intent.FILE_OPERATION, Intent.GIT, Intent.APP_LAUNCH,
        Intent.APP_CLOSE, Intent.SYSTEM_SECURITY, Intent.SYSTEM_STORAGE,
    ):
        timings["discussion_only_guarded"] = True
        routed = Intent.GENERAL_CHAT
    elif constraints:
        if (
            routed == Intent.TERMINAL
            and set(constraints) & {"NO_EXECUTE_COMMAND", "NO_EXECUTE_COMMANDS", "ONLY_INSPECT"}
        ):
            return (
                "Blocked command execution to strictly obey your read-only / no-execute constraint.",
                None,
            )
        if (
            routed == Intent.FILE_OPERATION
            and any(w in effective_message.lower() for w in ("delete", "remove", "erase", "wipe", "write", "modify", "edit", "fix"))
            and set(constraints) & {"NO_MODIFY_FILES", "NO_DELETE", "ONLY_INSPECT"}
        ):
            return (
                "Blocked file modification/deletion to strictly obey your read-only / preservation constraint.",
                None,
            )

    if intent_result.intent in _ACTION_INTENTS and routed not in _HANDLED_INTENTS and not getattr(structured, "is_discussion_only", False):
        clean_cmd = effective_message.strip()
        return f"I didn't run anything - want me to try {clean_cmd}?", None

    if routed in _HANDLED_INTENTS:
        t_tool_start = time.perf_counter()
        _h3 = active_deps.get_handle_phase3_intent(_handle_phase3_intent)
        reply = await _h3(routed, intent_result, effective_message, session_id, memory_context=memory_context)
        timings["tool_execution_ms"] = round((time.perf_counter() - t_tool_start) * 1000, 2)
        return reply, None

    is_priv_mem = bool(
        memory_context is not None
        and (bool(getattr(memory_context, "text", "")) or bool(getattr(memory_context, "items", [])))
        and getattr(memory_context, "is_private", None) is not False
    )
    selected_model = None
    try:
        route_profile = model_selector.select_route_profile(
            intent_result.intent,
            message=effective_message,
            is_voice=(getattr(exec_path, "name", "") == "FAST"),
            privacy_context={
                "local_only": is_priv_mem,
                "privacy_classification": "PRIVATE" if is_priv_mem else "PUBLIC",
            },
        )
        selected_model = route_profile.model
        timings["route_profile"] = route_profile.profile_name
        timings["num_ctx"] = route_profile.num_ctx
    except Exception:
        selected_model = None
    if selected_model is None:
        selected_model = model_selector.select_model(intent_result.intent)
    try:
        if token_sink is not None:
            prior_hist = history[:-1] if not request.skip_user_save else history
            reply = await _stream_llm_response(
                selected_model, exec_path, memory_context, session_id,
                effective_message, token_sink, turn_state, timings,
                preloaded_history=prior_hist,
            )
        else:
            t_model_start = time.perf_counter()
            reply = await asyncio.to_thread(
                ask_ollama, effective_message,
                history[:-1] if not request.skip_user_save else history,
                selected_model, memory_context, exec_path, None, active_deps,
            )
            reply = persona_filter(reply)
            timings["model_inference_ms"] = round((time.perf_counter() - t_model_start) * 1000, 2)
            meta = getattr(reply, "meta", None)
            if meta:
                timings["model_used"] = meta.get("model_used", selected_model)
                timings["fallback_used"] = meta.get("fallback_used", False)
                timings["prompt_tokens_est"] = meta.get("prompt_tokens_est", 0)
                timings["history_turns_used"] = meta.get("history_turns_used", 0)
        return reply, None
    except Exception as e:
        return "", await _handle_ollama_execution_error(
            e, selected_model, routed, exec_path, session_id, timings, trace_id, t_chat_start
        )


async def _broadcast_chat_response(
    reply: str,
    request: ChatRequest,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> TurnResult:
    """Save user + assistant messages, broadcast to UI, and return TurnResult."""
    timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    if not request.skip_user_save:
        save_message(session_id, "user", request.message)
        await manager.broadcast({
            "type": "message", "role": "user", "content": request.message,
            "session_id": session_id, "timestamp": now,
        })
    save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
    await manager.broadcast({
        "type": "message", "role": "assistant", "content": reply,
        "session_id": session_id, "timestamp": now,
        "timings": timings, "trace_id": trace_id,
    })
    return TurnResult(
        response=reply, session_id=session_id, timestamp=now,
        timings=timings, trace_id=trace_id,
    )


async def _save_and_return_assistant_turn(
    reply: str,
    session_id: str,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
) -> TurnResult:
    """Save assistant turn without broadcasting user message and return TurnResult."""
    timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})
    return TurnResult(
        response=reply, session_id=session_id, timestamp=now,
        timings=timings, trace_id=trace_id,
    )


def _skip_deterministic_memory(timings: dict) -> Any:
    """Reset memory context for deterministic intents."""
    from app.memory.unified_memory import MemoryContextResult
    timings["memory_injection_status"] = "skipped"
    timings["memory_context_tokens"] = 0
    timings["memories_selected"] = 0
    return MemoryContextResult(
        text="", items=[], memories_considered=0, memories_selected=0,
        memory_context_tokens=0, relevance_score=0.0,
        retrieval_ms=0.0, injection_status="skipped",
    )


async def _finalize_turn_result(
    reply: str,
    session_id: str,
    request: ChatRequest,
    routed: Intent,
    exec_path: ExecutionPath,
    timings: dict,
    trace_id: str,
    t_chat_start: float,
    source: str,
) -> TurnResult:
    """Finalize timings, broadcast SPEAKING and assistant response, return TurnResult."""
    timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id})

    if source == "text" and state_manager.state != JarvisState.ERROR and not request.skip_user_save:
        await state_manager.set_state(JarvisState.SPEAKING, manager.broadcast)

    await manager.broadcast({
        "type": "message", "role": "assistant", "content": reply,
        "session_id": session_id, "timestamp": now,
        "timings": timings, "trace_id": trace_id,
    })

    return TurnResult(
        response=reply, session_id=session_id, timestamp=now,
        timings=timings, trace_id=trace_id, model_used=timings.get("model_used"),
        fallback_used=timings.get("fallback_used", False), intent=routed, execution_path=exec_path,
    )


async def run_turn(
    request: ChatRequest,
    *,
    source: str = "text",
    token_sink: Optional[Callable[[str], Awaitable[None]]] = None,
    turn_state: Optional[VoiceTurnState] = None,
    deps: Optional[Deps] = None,
) -> TurnResult:
    """Orchestrate a single conversational or voice turn."""
    active_deps = deps or get_default_deps()
    session_id = request.session_id or str(uuid.uuid4())
    user_id = getattr(request, "user_id", None) or "default_user"
    t_chat_start = time.perf_counter()
    trace_id = str(uuid.uuid4())
    timings = {
        "context_resolution_ms": 0.0,
        "intent_classification_ms": 0.0,
        "memory_retrieval_ms": 0.0,
        "memories_considered": 0,
        "memories_selected": 0,
        "memory_context_tokens": 0,
        "memory_relevance_score": 0.0,
        "memory_injection_status": "skipped",
        "model_inference_ms": 0.0,
        "tool_execution_ms": 0.0,
        "total_turnaround_ms": 0.0,
        "model_used": TEXT_MODEL,
        "fallback_used": False,
        "prompt_tokens_est": 0,
        "history_turns_used": 0,
    }

    if turn_state and turn_state.cancel_event.is_set():
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        return TurnResult(
            response="", session_id=session_id, intent=Intent.GENERAL_CHAT,
            execution_path=ExecutionPath.FAST, timings=timings, trace_id=trace_id, timestamp=now,
        )

    proactive_engine.proactive_engine.note_user_activity()

    early_res, effective_message, prior_history, resolved_ref = await _resolve_turn_context(
        request, session_id, timings, t_chat_start, trace_id
    )
    if early_res:
        return early_res

    # JAR-034 & Task L: Controlled rejection or structured multi-step decomposition for oversized user instructions
    from app.ai.prompt_budget import estimate_tokens, analyze_long_instruction, MAX_SAFE_USER_TOKENS
    if estimate_tokens(effective_message) > MAX_SAFE_USER_TOKENS:
        long_info = analyze_long_instruction(effective_message, max_safe_tokens=MAX_SAFE_USER_TOKENS)
        if not long_info.get("rejected") and long_info.get("decomposed"):
            timings["long_instruction_decomposed"] = len(long_info.get("subtasks", []))
            if long_info.get("constraints"):
                timings["preserved_long_constraints"] = long_info["constraints"]
        else:
            est = estimate_tokens(effective_message)
            rejection_msg = (
                f"Your request exceeds the safe context limit (estimated ~{est} tokens, "
                f"limit is ~{MAX_SAFE_USER_TOKENS} tokens). To prevent executing incomplete commands "
                f"or losing critical constraints, please break your request into smaller parts "
                f"or upload content as a document."
            )
            now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
            timings["oversized_rejected"] = True
            save_message(session_id, "assistant", rejection_msg, metadata={"oversized_rejected": True})
            if source == "text":
                await manager.broadcast({
                    "type": "message", "role": "assistant", "content": rejection_msg,
                    "session_id": session_id, "timestamp": now,
                })
            return TurnResult(
                response=rejection_msg, session_id=session_id, intent=Intent.GENERAL_CHAT,
                execution_path=ExecutionPath.FAST, timings=timings, trace_id=trace_id, timestamp=now,
            )

    pleas_res = await _check_turn_pleasantries(
        request, effective_message, session_id, timings, trace_id, t_chat_start
    )
    if pleas_res:
        return pleas_res

    v_pre = check_voice_pre_routing(
        effective_message=effective_message, session_id=session_id, source=source,
        turn_state=turn_state, t_chat_start=t_chat_start, timings=timings, trace_id=trace_id,
    )
    if v_pre is not None:
        return v_pre

    exec_path, fast_ci, memory_context = _assemble_turn_memory(
        effective_message, session_id, user_id, timings, has_active_docs=bool(_recall_documents(session_id))
    )

    pending_res = await _check_turn_pending_confirmations(
        request, session_id, exec_path, timings, trace_id, t_chat_start, active_deps, memory_context, user_id
    )
    if pending_res:
        return pending_res

    history = await _record_user_turn(request, effective_message, resolved_ref, prior_history, session_id)

    att_res = await _handle_attachment_followup(
        request, effective_message, session_id, history, memory_context, timings, trace_id, t_chat_start
    )
    if att_res:
        return att_res

    meta_res, current_context, context_ref = await _handle_context_and_meta(
        request, effective_message, session_id, exec_path, timings, trace_id, t_chat_start, active_deps
    )
    if meta_res:
        return meta_res

    if source == "text":
        await state_manager.set_state(JarvisState.THINKING, manager.broadcast)

    try:
        routed_res, intent_res, routed = await _classify_and_route_turn(
            request, effective_message, session_id, exec_path, timings, trace_id, t_chat_start,
            history, active_deps, memory_context, fast_ci, current_context, context_ref
        )
        if routed_res:
            return routed_res

        if routed in DETERMINISTIC_SYSTEM_INTENTS:
            memory_context = _skip_deterministic_memory(timings)

        v_post = await check_voice_post_classification(
            effective_message=effective_message, routed=routed, session_id=session_id,
            source=source, turn_state=turn_state, exec_path=exec_path, t_chat_start=t_chat_start,
            timings=timings, trace_id=trace_id,
        )
        if v_post:
            return v_post

        reply, err_turn = await _execute_intent_or_llm(
            routed, intent_res, effective_message, session_id, history, memory_context,
            exec_path, active_deps, token_sink, turn_state, timings, trace_id, t_chat_start, request
        )
        if err_turn:
            return err_turn

        return await _finalize_turn_result(
            reply, session_id, request, routed, exec_path, timings, trace_id, t_chat_start, source
        )
    finally:
        if source == "text":
            await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)


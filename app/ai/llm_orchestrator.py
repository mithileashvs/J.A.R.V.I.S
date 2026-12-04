"""
JARVIS LLM orchestration layer (Phase 5, Sections 2 & 3).

Wraps the existing Ollama integration (main.py's ask_ollama() /
intent_router.py's classify(), both already using the `ollama` package
directly) with:

  - bounded conversation memory (never sends unlimited history)
  - a summarized-older-turns fallback once history exceeds the bound
  - context-aware prompt construction (folds in context_manager's
    GatheredContext block)

This module does NOT execute tools and does NOT decide permissions —
it only builds the message list an LLM call should receive and,
optionally, makes that call. main.py remains free to keep calling
ask_ollama() directly for the plain butler-voice chit-chat path; this
module is for Phase 5's new assistant modes, which need longer,
structured prompts that ask_ollama()'s one-sentence system prompt
isn't shaped for.

The actual `ollama.chat(...)` call is isolated behind `_call_model` so
tests can monkeypatch it without a live Ollama server, matching how
test_phase3.py already mocks `ollama.chat` for intent_router.classify.
"""

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE
from app.config import ALLOW_HEAVY_FALLBACK, TEXT_MODEL

logger = logging.getLogger("jarvis-orchestrator")

# Hard bound on how many prior turns get sent verbatim. Matches the
# same order of magnitude as context_manager's
# _CONVERSATION_HISTORY_LIMIT (6) but kept as this module's own
# constant since orchestrator prompts (study/CSE explanations) can
# reasonably want a couple more turns of back-and-forth than a
# context-block summary needs — see module docstring: "Do NOT blindly
# send unlimited conversation history to Ollama."
MAX_VERBATIM_TURNS = 8

# Once a single message's content exceeds this many characters, it's
# truncated with a marker rather than sent in full — a pasted stack
# trace or file dump in earlier conversation shouldn't balloon every
# subsequent prompt.
MAX_MESSAGE_CHARS = 1200


@dataclass
class OrchestratedPrompt:
    system_prompt: str
    messages: list[dict]           # [{"role": "user"/"assistant", "content": ...}, ...]
    summarized_count: int = 0      # how many older turns got folded into a summary line
    context_block: Optional[str] = None


def _truncate(content: str) -> str:
    if len(content) <= MAX_MESSAGE_CHARS:
        return content
    return content[:MAX_MESSAGE_CHARS] + f"... [truncated, {len(content) - MAX_MESSAGE_CHARS} more chars]"


def _summarize_older_turns(older: list[dict]) -> Optional[str]:
    """
    Deliberately simple, local, extractive summary (Section 15: "Do
    not over-engineer this phase") — no LLM call, no vector store.
    Picks out the user's messages (what they asked/wanted across the
    turns being dropped) since that's what's most useful for a
    follow-up to still make sense; assistant replies from those older
    turns are omitted from the summary since context_manager's own
    context block already covers durable facts (project, files) and
    duplicating full replies would defeat the point of bounding.
    """
    if not older:
        return None
    user_asks = [m["content"].strip() for m in older if m.get("role") == "user" and m.get("content", "").strip()]
    if not user_asks:
        return None
    preview = "; ".join(a[:80] for a in user_asks[-5:])
    return f"(Earlier in this conversation, the user also asked about: {preview})"


def build_bounded_messages(
    history: list[dict],
    max_turns: int = MAX_VERBATIM_TURNS,
) -> tuple[list[dict], int]:
    """
    Pure function: given full history (oldest first, same shape as
    memory.get_history()'s return), return (bounded_messages,
    summarized_count). Bounded_messages only contains role in
    {"user","assistant"} and is truncated per-message.
    """
    relevant = [m for m in history if m.get("role") in ("user", "assistant")]
    if len(relevant) <= max_turns:
        return (
            [{"role": m["role"], "content": _truncate(m["content"])} for m in relevant],
            0,
        )

    older = relevant[: len(relevant) - max_turns]
    recent = relevant[len(relevant) - max_turns:]
    bounded = [{"role": m["role"], "content": _truncate(m["content"])} for m in recent]

    summary = _summarize_older_turns(older)
    if summary:
        bounded.insert(0, {"role": "assistant", "content": summary})

    return bounded, len(older)


def build_prompt(
    task_system_prompt: str,
    history: list[dict],
    context_block: Optional[str] = None,
    max_turns: int = MAX_VERBATIM_TURNS,
    memory_block: Optional[str] = None,
) -> OrchestratedPrompt:
    """
    Assemble a full prompt for an assistant call. task_system_prompt
    is the assistant-specific instructions. Folds in context_block and
    centralized memory_block when provided, guarding against duplicate injection.
    """
    bounded, summarized_count = build_bounded_messages(history, max_turns=max_turns)

    system_prompt = task_system_prompt
    if context_block:
        system_prompt = f"{task_system_prompt}\n\nContext:\n{context_block}"

    if memory_block and "# Recalled Facts" not in system_prompt:
        system_prompt = f"{system_prompt}\n\n{memory_block}"

    return OrchestratedPrompt(
        system_prompt=system_prompt,
        messages=bounded,
        summarized_count=summarized_count,
        context_block=context_block,
    )


from app.ai.persona import say

# ── Model call (isolated for testability / graceful degradation) ──

EMPTY_FALLBACK_TEXT = say("err_llm_trouble")
ERROR_FALLBACK_TEXT = say("err_circuits_busy")


class LLMResponse(str):
    """A string subclass that carries LLM execution metadata."""
    meta: dict

    def __new__(cls, content: str, meta=None):
        instance = super().__new__(cls, content)
        instance.meta = dict(meta or {})
        return instance


_chat_caller: Optional[Callable[..., Any]] = None
_list_caller: Optional[Callable[..., Any]] = None


def set_chat_caller(fn: Optional[Callable[..., Any]]) -> None:
    """Dependency injection for chat completion testing without inspecting mock objects."""
    global _chat_caller
    _chat_caller = fn


def set_list_caller(fn: Optional[Callable[..., Any]]) -> None:
    """Dependency injection for model listing testing without inspecting mock objects."""
    global _list_caller
    _list_caller = fn


def _chat_call(client, **kwargs):
    """Call Ollama chat API, delegating to injected caller or client/module."""
    if _chat_caller is not None:
        return _chat_caller(**kwargs)
    import ollama
    if hasattr(ollama, "_client") and ollama.chat != getattr(ollama._client, "chat", None):
        return ollama.chat(**kwargs)
    if client is not None:
        return client.chat(**kwargs)
    return ollama.chat(**kwargs)


def _is_model_installed(target_model: str) -> bool:
    """Check if target_model is present in local Ollama library using exact tag matching."""
    try:
        import ollama
        if _list_caller is not None:
            res = _list_caller()
        elif hasattr(ollama, "_client") and ollama.list != getattr(ollama._client, "list", None):
            res = ollama.list()
        else:
            client = get_ollama_client(5.0)
            res = client.list() if hasattr(client, "list") else ollama.list()
        models = res.get("models", []) if isinstance(res, dict) else getattr(res, "models", [])

        target_norm = target_model if ":" in target_model else f"{target_model}:latest"
        for m in models:
            m_name = m.get("model", "") if isinstance(m, dict) else getattr(m, "model", "")
            m_norm = m_name if ":" in m_name else f"{m_name}:latest"
            if m_norm.lower() == target_norm.lower() or m_name.lower() == target_model.lower():
                return True
        return False
    except Exception:
        return False


def _extract_message_parts(response: Any) -> tuple[str, str]:
    """Extract (content, thinking) safely from dict or Ollama response objects."""
    if response is None:
        return "", ""
    if hasattr(response, "message"):
        msg = response.message
        content = getattr(msg, "content", "") or ""
        thinking = getattr(msg, "thinking", "") or ""
        return str(content), str(thinking)
    if isinstance(response, dict):
        msg = response.get("message") or {}
        if isinstance(msg, dict):
            return str(msg.get("content", "") or ""), str(msg.get("thinking", "") or "")
    return "", ""


def _resolve_think_flag(explicit_think: Optional[bool]) -> bool:
    """Resolve whether model thinking traces are enabled (default False for low latency)."""
    if explicit_think is not None:
        return bool(explicit_think)
    import os
    return os.getenv("JARVIS_OLLAMA_THINK", "false").strip().lower() in ("true", "1", "yes")


def call_llm_with_fallback(
    messages: list[dict],
    *,
    model: Optional[str] = None,
    temperature: float = 0.7,
    num_predict: int = 800,
    keep_alive: Optional[str] = None,
    local_only: Optional[bool] = False,
    privacy_classification: Optional[str] = None,
    think: Optional[bool] = None,
) -> str:
    """
    Central response-generation mechanism with bounded retries, metadata tracking, and constrained local fallback.
    Returns an LLMResponse string with attached .meta dictionary.
    Never leaks raw thinking tokens, never hangs with an empty reply when thinking exhausts num_predict,
    and never authorizes cloud fallback merely because a local thinking run exhausted its output budget.
    """
    from reasoning_sanitizer import strip_reasoning_traces

    primary_model = model or TEXT_MODEL
    use_think = _resolve_think_flag(think)
    # Give thinking-enabled calls a sufficient reasoning+answer budget while keeping fast mode crisp.
    base_predict = max(num_predict, 60)
    safe_predict = max(base_predict, 640) if use_think else base_predict

    client = get_ollama_client(45.0 if use_think else 25.0)
    retry_client = get_ollama_client(25.0)

    last_err: Optional[Exception] = None
    was_empty_response = False
    was_thinking_exhausted = False

    try:
        from app.core.concurrency import LocalInferenceGuard
        inference_guard = LocalInferenceGuard(timeout=60.0 if use_think else 30.0)
    except Exception:
        inference_guard = None

    # Local execution wrapped with concurrency guard
    def _execute_local_attempts():
        nonlocal last_err, was_empty_response, was_thinking_exhausted
        # 1. Primary Attempt
        try:
            response = _chat_call(
                client,
                model=primary_model,
                messages=messages,
                options=get_ollama_options("chat", {
                    "temperature": temperature,
                    "num_predict": safe_predict,
                }),
                keep_alive=keep_alive or DEFAULT_KEEP_ALIVE,
                think=use_think,
            )
            raw_content, raw_thinking = _extract_message_parts(response)
            clean_text = strip_reasoning_traces(raw_content)
            if clean_text:
                return LLMResponse(clean_text, {
                    "model_used": primary_model,
                    "fallback_used": False,
                    "retries": 0,
                    "thinking_used": bool(use_think and (raw_thinking or "<think>" in raw_content.lower())),
                })
            was_empty_response = True
            was_thinking_exhausted = bool(raw_thinking or "<think>" in raw_content.lower() or use_think)
            logger.warning(
                f"[llm_orchestrator] Primary model '{primary_model}' returned empty visible content "
                f"(thinking_exhausted={was_thinking_exhausted}). Retrying with think=False..."
            )
        except Exception as e:
            last_err = e
            logger.warning(f"[llm_orchestrator] Primary model '{primary_model}' error: {e}. Retrying...")

        # 2. Single Bounded Retry on Primary (always force think=False on empty/exhaustion or think timeout recovery)
        try:
            force_fast_retry = was_empty_response or use_think
            retry_temp = 0.3 if force_fast_retry else temperature
            retry_predict = min(max(base_predict, 256) + 150, 1500) if force_fast_retry else base_predict
            retry_think = False if force_fast_retry else use_think
            retry_resp = _chat_call(
                retry_client if not retry_think else client,
                model=primary_model,
                messages=messages,
                options=get_ollama_options("chat", {
                    "temperature": retry_temp,
                    "num_predict": retry_predict,
                }),
                keep_alive=keep_alive or DEFAULT_KEEP_ALIVE,
                think=retry_think,
            )
            raw_content, _ = _extract_message_parts(retry_resp)
            clean_text = strip_reasoning_traces(raw_content)
            if clean_text:
                return LLMResponse(clean_text, {
                    "model_used": primary_model,
                    "fallback_used": False,
                    "retries": 1,
                    "recovered_from_empty_thinking": was_thinking_exhausted,
                })
        except Exception as e:
            last_err = e
            logger.warning(f"[llm_orchestrator] Retry on primary '{primary_model}' failed: {e}")

        # If the issue was purely empty content on both tries (no network/model error):
        # Return honest bounded fallback without activating cloud or leaking thinking.
        if last_err is None:
            return LLMResponse(EMPTY_FALLBACK_TEXT, {
                "model_used": primary_model,
                "fallback_used": False,
                "retries": 1,
                "empty_visible_fallback": True,
                "recovered_from_empty_thinking": was_thinking_exhausted,
            })

        # 3. Local 8B Model Fallback (Strictly Constrained)
        fallback_model = "llama3.1:8b"
        if ALLOW_HEAVY_FALLBACK and primary_model != fallback_model and _is_model_installed(fallback_model):
            try:
                logger.info(f"[llm_orchestrator] ALLOW_HEAVY_FALLBACK is True; attempting installed '{fallback_model}'...")
                fb_response = _chat_call(
                    client,
                    model=fallback_model,
                    messages=messages,
                    options=get_ollama_options("chat", {
                        "temperature": temperature,
                        "num_predict": safe_predict,
                    }),
                    keep_alive="2m",
                    think=False,
                )
                raw_content = fb_response.message.content if hasattr(fb_response, "message") else fb_response.get("message", {}).get("content", "")
                clean_text = strip_reasoning_traces(raw_content)
                if clean_text:
                    return LLMResponse(clean_text, {
                        "model_used": fallback_model,
                        "fallback_used": True,
                        "retries": 1,
                    })
            except Exception as fb_err:
                logger.warning(f"[llm_orchestrator] Heavy fallback '{fallback_model}' failed: {fb_err}")
        return None

    if inference_guard:
        with inference_guard:
            res = _execute_local_attempts()
            if res:
                return res
    else:
        res = _execute_local_attempts()
        if res:
            return res

    # 4. Cloud Fallback (Gemini Provider if configured)
    import app.config as cfg
    cloud_fallback_enabled = (
        bool(getattr(cfg, "CLOUD_USE_ENABLED", False))
        and bool(getattr(cfg, "GEMINI_ENABLED", False))
        and bool(getattr(cfg, "GEMINI_FALLBACK_ENABLED", False))
    )
    is_oversized_err = last_err and any(
        kw in str(last_err).lower()
        for kw in ("context length", "exceeds", "too large", "oversized", "token limit")
    )
    if is_oversized_err:
        logger.info("[llm_orchestrator] Cloud fallback suppressed: request exceeds local context bounds (JAR-034).")
        return LLMResponse(
            "Request exceeds local model context bounds. Please reduce prompt size or use document chunking.",
            {"model_used": primary_model, "fallback_used": False, "oversized": True}
        )
    elif local_only or (privacy_classification is not None and str(privacy_classification).upper() in ("PRIVATE", "SENSITIVE", "CONFIDENTIAL", "RESTRICTED", "UNKNOWN")):
        logger.info("[llm_orchestrator] Cloud fallback suppressed: request flagged local_only or restricted privacy classification.")
        return LLMResponse(
            "Local model inference failed. Cloud fallback is blocked because this request contains private context.",
            {"model_used": primary_model, "fallback_used": False, "privacy_blocked": True}
        )
    elif cloud_fallback_enabled:
        try:
            from app.ai.gemini_provider import gemini_provider
            if gemini_provider.is_available:
                user_msg = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
                sys_msg = next((m["content"] for m in messages if m.get("role") == "system"), None)
                gemini_res = gemini_provider.generate_content(
                    user_msg,
                    system_instruction=sys_msg,
                    messages=messages,
                    local_only=local_only,
                    privacy_classification=privacy_classification,
                )
                if gemini_res:
                    return LLMResponse(gemini_res, {
                        "model_used": "gemini",
                        "fallback_used": True,
                        "retries": 1,
                    })
        except Exception as g_err:
            logger.warning(f"[llm_orchestrator] Gemini cloud fallback failed: {g_err}")

    # 5. Model failure: raise error so /chat handles it and returns 503
    logger.error(f"[llm_orchestrator] All generation paths failed: {last_err}")
    if last_err is not None:
        raise last_err
    raise RuntimeError("Ollama generation failed: all local and cloud model attempts exhausted without producing content.")


def call_llm_with_meta(
    messages: list[dict],
    *,
    model: Optional[str] = None,
    temperature: float = 0.7,
    num_predict: int = 800,
    keep_alive: Optional[str] = None,
    local_only: Optional[bool] = False,
    privacy_classification: Optional[str] = None,
) -> tuple[str, dict]:
    """Helper returning (text, meta_dict)."""
    res = call_llm_with_fallback(
        messages,
        model=model,
        temperature=temperature,
        num_predict=num_predict,
        keep_alive=keep_alive,
        local_only=local_only,
        privacy_classification=privacy_classification,
    )
    meta = getattr(res, "meta", {
        "model_used": model or TEXT_MODEL,
        "fallback_used": False,
        "retries": 0,
    })
    return str(res), meta



def stream_llm_tokens(
    messages: list[dict],
    *,
    model: Optional[str] = None,
    temperature: float = 0.7,
    num_predict: int = 250,
    keep_alive: str = DEFAULT_KEEP_ALIVE,
    local_only: Optional[bool] = False,
    privacy_classification: Optional[str] = None,
    think: Optional[bool] = None,
):
    """
    Generator yielding clean text chunks from local Ollama model in real-time.
    Suppresses or strips internal reasoning tokens and guarantees zero silent empty
    replies when thinking traces exhaust bounded budgets.
    """
    from reasoning_sanitizer import StreamingReasoningFilter

    if model is None:
        from app.config import TEXT_MODEL
        model = TEXT_MODEL

    use_think = _resolve_think_flag(think)
    base_predict = max(num_predict, 60)
    safe_predict = max(base_predict, 640) if use_think else base_predict
    emitted_parts: list[str] = []
    stream_filter = StreamingReasoningFilter()

    try:
        from app.core.concurrency import LocalInferenceGuard
        guard = LocalInferenceGuard(timeout=60.0 if use_think else 30.0)
    except Exception:
        guard = None

    try:
        from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE
        stream_client = get_ollama_client(45.0 if use_think else 25.0)
        from app.ai.llm_orchestrator import _chat_call

        if guard:
            guard.__enter__()

        stream = _chat_call(
            stream_client,
            model=model,
            messages=messages,
            options=get_ollama_options("chat", {
                "temperature": temperature,
                "num_predict": safe_predict,
            }),
            keep_alive=keep_alive or DEFAULT_KEEP_ALIVE,
            stream=True,
            think=use_think,
        )
        try:
            for chunk in stream:
                content, _ = _extract_message_parts(chunk)
                if content:
                    safe_delta = stream_filter.feed(content)
                    if safe_delta:
                        emitted_parts.append(safe_delta)
                        yield safe_delta
            tail = stream_filter.flush()
            if tail:
                emitted_parts.append(tail)
                yield tail
        finally:
            if hasattr(stream, "close"):
                try:
                    stream.close()
                except Exception:
                    pass
            if guard:
                guard.__exit__(None, None, None)

        # Recover cleanly if stream completed without yielding any visible text
        # (e.g., thinking tokens exhausted bounded num_predict without visible output).
        if not "".join(emitted_parts).strip():
            logger.warning(
                f"[llm_orchestrator] Streaming call for '{model}' completed with 0 visible chars; "
                "retrying once with think=False."
            )
            recovered = call_llm_with_fallback(
                messages,
                model=model,
                temperature=0.3,
                num_predict=max(base_predict, 256),
                keep_alive=keep_alive,
                local_only=local_only,
                privacy_classification=privacy_classification,
                think=False,
            )
            if recovered and str(recovered).strip():
                emitted_parts.append(str(recovered))
                yield str(recovered)
    except GeneratorExit:
        if guard:
            try:
                guard.__exit__(None, None, None)
            except Exception:
                pass
        raise
    except Exception as e:
        if guard:
            try:
                guard.__exit__(None, None, None)
            except Exception:
                pass
        logger.warning(f"[llm_orchestrator] Streaming error: {e}. Falling back...")
        emitted_str = "".join(emitted_parts)
        if not emitted_str:
            try:
                full_res = call_llm_with_fallback(
                    messages,
                    model=model,
                    temperature=temperature,
                    num_predict=base_predict,
                    keep_alive=keep_alive,
                    local_only=local_only,
                    privacy_classification=privacy_classification,
                    think=False,
                )
                if full_res:
                    yield full_res
            except Exception as fb_err:
                logger.error(f"[llm_orchestrator] Initial fallback failed: {fb_err}")
                raise
        else:
            # JAR-035: Do NOT attempt fallback after partial output has already been streamed.
            # Silently appending a new full-fallback generation produces disjointed or duplicate text.
            logger.warning(
                f"[llm_orchestrator] Stream interrupted mid-stream after {len(emitted_parts)} chunks ({len(emitted_str)} chars). "
                "Terminating incomplete stream cleanly without appending disjointed fallback."
            )
            return


_LAST_CLIENT_TIMEOUT_ID: Optional[int] = None


def _call_model(
    system_prompt: str,
    messages: list[dict],
    user_message: str,
    model: Optional[str] = None,
    **kwargs,
) -> str:
    global _LAST_CLIENT_TIMEOUT_ID
    try:
        import ollama
        import httpx
        if hasattr(ollama, "_client") and hasattr(ollama._client, "_client"):
            http_c = ollama._client._client
            if _LAST_CLIENT_TIMEOUT_ID != id(http_c):
                if hasattr(http_c, "timeout") and getattr(getattr(http_c, "timeout", None), "read", 0) < 60.0:
                    http_c.timeout = httpx.Timeout(timeout=60.0, connect=5.0)
                _LAST_CLIENT_TIMEOUT_ID = id(http_c)
    except Exception:
        pass

    full_messages = [{"role": "system", "content": system_prompt}]
    full_messages.extend(messages)
    full_messages.append({"role": "user", "content": user_message})

    return call_llm_with_fallback(
        full_messages,
        model=model,
        temperature=kwargs.get("temperature", 0.4),
        num_predict=kwargs.get("num_predict", 1200),
    )


def run(
    task_system_prompt: str,
    user_message: str,
    history: list[dict],
    context_block: Optional[str] = None,
    max_turns: int = MAX_VERBATIM_TURNS,
    model_caller: Optional[Callable[..., str]] = None,
    model: Optional[str] = None,
    num_predict: int = 1200,
    temperature: float = 0.4,
    memory_block: Optional[str] = None,
) -> str:
    """
    Build a bounded, context-aware prompt and call the model.

    Never crashes the assistant (Section 16: "J.A.R.V.I.S should
    continue operating where possible") — if the model call fails
    (Ollama unavailable, timeout, malformed response), this returns an
    honest apology string instead of raising, matching main.py's
    existing ask_ollama() error-handling convention at the /chat layer.

    model_caller lets callers (and tests) inject a stand-in for
    ollama.chat without needing a live server.

    model: optional model name override, e.g. from model_selector.py's
    select_model() for a coding-classified request. When omitted,
    _call_model's own default (config.TEXT_MODEL) is used, exactly as
    before this parameter existed — existing callers (workflows/
    exam_prep.py, workflows/hackathon.py, workflows/study_session.py)
    are unaffected since none of them pass this yet.
    """
    prompt = build_prompt(task_system_prompt, history, context_block, max_turns, memory_block=memory_block)
    try:
        if model_caller is not None:
            # Injected test/mock callers keep their original 3-arg
            # contract (system_prompt, messages, user_message) — do
            # NOT forward `model` here, since existing tests
            # (test_phase5.py's test_run_uses_injected_model_caller)
            # already inject callers with exactly that signature and
            # no **kwargs; passing model= would break them.
            return model_caller(prompt.system_prompt, prompt.messages, user_message)
        try:
            return _call_model(
                prompt.system_prompt,
                prompt.messages,
                user_message,
                model=model,
                temperature=temperature,
                num_predict=num_predict,
            )
        except TypeError:
            return _call_model(
                prompt.system_prompt,
                prompt.messages,
                user_message,
                model=model,
            )
    except Exception as e:
        logger.error(f"[orchestrator] model call failed: {e}")
        return say("err_ollama_trouble")

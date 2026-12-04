"""
JARVIS model selector.

One reusable place that decides which Ollama model a given request
should use, so the decision isn't duplicated/hardcoded across main.py,
core/llm_orchestrator.py, and anywhere else that calls Ollama.

Deliberately NOT a keyword matcher. Model selection is based entirely
on:
  - the intent already classified by intent_router.py's LLM-based
    classify() (semantic, not string-matching "python"/"java"/"code"
    in the raw message), and
  - whether an image is actually attached (from real attachment/
    context state — see main.py's _recall_attachment/cached_image —
    never inferred from words like "look"/"see"/"image" in the text).

This module does not call Ollama, does not execute tools, and does
not decide permissions — it only answers "which model" for a request
that's already been classified. Callers (main.py, core/llm_orchestrator.py)
remain responsible for actually making the call and for tool/permission
handling, exactly as before this module existed.
"""

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from app.config import TEXT_MODEL, CODING_MODEL, VISION_MODEL
from intent_router import Intent

logger = logging.getLogger("jarvis-model-selector")

# Standard token budgets across turns
DEFAULT_NUM_PREDICT_FAST = 160
DEFAULT_NUM_PREDICT_STANDARD = 300
DEFAULT_NUM_PREDICT_ADVANCED = 1200

# Intents that represent coding / software-engineering work. Matches
# intent_router.py's own CODE_ANALYSIS/CODE_EXPLANATION/DEBUG/
# DEVELOPER_MODE/PROJECT_ANALYSIS guidance ("about existing code,
# errors, project structure, or debugging"). This set is the single
# place that decides "is this intent coding-flavored" — add a new
# coding-shaped intent here, not as a special case at each call site.
_CODING_INTENTS = {
    Intent.CODE_ANALYSIS,
    Intent.CODE_EXPLANATION,
    Intent.DEBUG,
    Intent.DEVELOPER_MODE,
    Intent.PROJECT_ANALYSIS,
    Intent.CODE_GENERATION,
}


def is_vision_model(model_name: Optional[str]) -> bool:
    """Return True if model_name explicitly supports multimodal image input."""
    if not model_name:
        return False
    name_lower = model_name.lower()
    return any(v in name_lower for v in ("vision", "vl", "llava", "minicpm-v", "moondream", "bakllava", "cogvlm"))


def select_model(intent: Intent, *, has_image: bool = False) -> Optional[str]:
    """
    Return the Ollama model name to use for this request.

    has_image must reflect an ACTUAL attached/cached image (main.py's
    cached_image / an upload this turn) — never inferred from the
    message text. If has_image is True, the vision model always wins
    regardless of intent, since a request with a real image attached
    needs the model that can actually see it.

    Returns None only when has_image=True but VISION_MODEL isn't
    configured — callers must treat None as "no usable model", the
    same honest-failure contract main.py's /chat/upload already uses
    ("no vision model configured"), never silently falling back to a
    text-only model for an image request.
    """
    if has_image:
        model = VISION_MODEL
        if not model:
            logger.warning(
                "[MODEL] image attached but no vision model configured — "
                "refusing to proceed without a model."
            )
            return None
        logger.info(f"[MODEL] intent={intent.value} category=vision model={model}")
        return model

    if intent in _CODING_INTENTS:
        model = CODING_MODEL or TEXT_MODEL  # fall back if coding model unset
        category = "coding" if CODING_MODEL else "coding(fallback->general)"
    else:
        model = TEXT_MODEL
        category = "general_chat"

    logger.info(f"[MODEL] intent={intent.value} category={category} model={model}")
    return model


def check_model_availability() -> dict:
    """
    Lightweight startup diagnostic (Section "MODEL AVAILABILITY" of
    the routing spec): confirms the 3 configured models are actually
    pulled in Ollama, using ollama.list() — a cheap metadata call, not
    a generation request (main.py's existing startup check already
    does a live `ollama.chat(...)` ping against TEXT_MODEL for that;
    this is a separate, additional check covering CODING_MODEL and
    VISION_MODEL too, without firing 2 more real generation calls at
    every startup).

    Never downloads a missing model — only reports what's missing so
    the person can `ollama pull` it themselves. Never raises; a
    failure to even reach Ollama here is reported as
    available=False for every configured model rather than crashing
    startup (matches config.py's validate()/main.py's existing Ollama
    check: only genuinely load-bearing failures should ever raise at
    import/startup time).
    """
    configured = {
        "text": TEXT_MODEL,
        "coding": CODING_MODEL,
        "vision": VISION_MODEL,
    }
    result = {"checked": True, "models": {}}

    try:
        import ollama
        installed_response = ollama.list()
        installed_names = {m.get("model") or m.get("name") for m in installed_response.get("models", [])}
    except Exception as e:
        logger.warning(f"[MODEL] Could not reach Ollama to check model availability: {e}")
        for label, name in configured.items():
            result["models"][label] = {"name": name or None, "available": False}
        result["checked"] = False
        return result

    for label, name in configured.items():
        if not name:
            result["models"][label] = {"name": None, "available": False}
            continue
        # Ollama tags are matched loosely (with/without ":latest")
        # since `ollama list` and JARVIS_*_MODEL env vars don't always
        # agree on whether the ":latest" suffix is spelled out.
        available = name in installed_names or f"{name}:latest" in installed_names or name.split(":")[0] in {n.split(":")[0] for n in installed_names}
        result["models"][label] = {"name": name, "available": available}
        if not available:
            logger.warning(f"[MODEL] Configured {label} model '{name}' does not appear to be pulled in Ollama.")

    return result


# ── Phase 5: Adaptive Task-Aware Routing Profile (Task J) ──────────────────

@dataclass
class TaskRouteProfile:
    """Routing recommendation bounded by local 6GB VRAM and JAR-048 cloud policy."""
    model: Optional[str]
    profile_name: str  # FAST_DETERMINISTIC | STANDARD_LOCAL | DEEP_LOCAL | VISION_LOCAL | CLOUD_GEMINI
    num_predict: int
    temperature: float
    num_ctx: int = 2048
    requires_llm: bool = True
    cloud_authorized: bool = False
    allow_thinking: bool = False
    reason: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def is_cloud_route_authorized(
    *,
    combined_context: str = "",
    local_only: Optional[bool] = False,
    privacy_classification: Optional[str] = None,
    explicit_allow_private: bool = False,
) -> tuple[bool, str]:
    """Authoritative check for cloud routing respecting JAR-048 & privacy boundaries."""
    import app.config as cfg
    if not (
        bool(getattr(cfg, "CLOUD_USE_ENABLED", False))
        and bool(getattr(cfg, "GEMINI_ENABLED", False))
    ):
        return False, "Cloud routing disabled by authoritative app.config."
    try:
        from app.ai.gemini_provider import check_cloud_transmission_authorization
        allowed, reason = check_cloud_transmission_authorization(
            combined_context=combined_context,
            explicit_allow_private=explicit_allow_private,
            local_only=local_only,
            privacy_classification=privacy_classification,
        )
        return bool(allowed), reason or ("Authorized" if allowed else "Blocked by privacy policy")
    except Exception as e:
        return False, f"Cloud authorization check failed closed: {e}"


def select_route_profile(
    intent: Intent,
    *,
    message: str = "",
    has_image: bool = False,
    is_voice: bool = False,
    complexity_hint: str = "auto",  # auto | simple | complex
    privacy_context: Optional[dict[str, Any]] = None,
) -> TaskRouteProfile:
    """Select an adaptive model and sampling profile within hardware and privacy limits.

    - Preserves local single-model 6GB VRAM baseline (num_ctx=2048).
    - Uses fast/small prediction budgets for simple conversational & voice turns.
    - Uses higher prediction budgets and coding model for debugging/planning/analysis.
    - Never bypasses app.config or private-memory/local_only restrictions for cloud routing.
    """
    from app.ai.ollama_options import DEFAULT_NUM_CTX

    pctx = privacy_context or {}
    local_only = bool(pctx.get("local_only", False))
    privacy_cls = pctx.get("privacy_classification")
    combined_ctx = str(pctx.get("combined_context", message or ""))

    if has_image:
        vision_model = select_model(intent, has_image=True)
        return TaskRouteProfile(
            model=vision_model,
            profile_name="VISION_LOCAL",
            num_predict=DEFAULT_NUM_PREDICT_STANDARD,
            temperature=0.3,
            num_ctx=DEFAULT_NUM_CTX,
            requires_llm=bool(vision_model),
            cloud_authorized=False,
            reason="Vision request routed to configured local vision model.",
        )

    low = (message or "").strip().lower()
    word_count = len(low.split())
    deep_intents = {
        Intent.DEBUG,
        Intent.CODE_ANALYSIS,
        Intent.CODE_EXPLANATION,
        Intent.CODE_GENERATION,
        Intent.PROJECT_ANALYSIS,
        Intent.DEVELOPER_MODE,
    }
    fast_intents = {
        Intent.SYSTEM_MONITOR,
        Intent.APP_LAUNCH,
        Intent.APP_CLOSE,
        Intent.REMINDER,
        Intent.SYSTEM_SECURITY,
        Intent.SYSTEM_STORAGE,
    }

    if intent in fast_intents and complexity_hint != "complex" and word_count <= 14:
        return TaskRouteProfile(
            model=TEXT_MODEL,
            profile_name="FAST_DETERMINISTIC",
            num_predict=DEFAULT_NUM_PREDICT_FAST,
            temperature=0.2 if is_voice else 0.35,
            num_ctx=DEFAULT_NUM_CTX,
            requires_llm=False,
            cloud_authorized=False,
            reason="Low-latency deterministic/short profile for simple or voice turn.",
        )

    selected_local = select_model(intent, has_image=False)
    if intent in deep_intents or complexity_hint == "complex" or word_count > 35:
        cloud_ok, cloud_reason = is_cloud_route_authorized(
            combined_context=combined_ctx,
            local_only=local_only,
            privacy_classification=privacy_cls,
        )
        return TaskRouteProfile(
            model=selected_local,
            profile_name="DEEP_LOCAL",
            num_predict=DEFAULT_NUM_PREDICT_ADVANCED if not is_voice else DEFAULT_NUM_PREDICT_STANDARD,
            temperature=0.25 if intent in _CODING_INTENTS else 0.45,
            num_ctx=DEFAULT_NUM_CTX,
            requires_llm=True,
            cloud_authorized=cloud_ok,
            reason=f"Deep reasoning/coding profile (local={selected_local}; cloud={cloud_reason}).",
        )

    cloud_ok, cloud_reason = is_cloud_route_authorized(
        combined_context=combined_ctx,
        local_only=local_only,
        privacy_classification=privacy_cls,
    )
    return TaskRouteProfile(
        model=selected_local,
        profile_name="STANDARD_LOCAL",
        num_predict=DEFAULT_NUM_PREDICT_FAST if is_voice else DEFAULT_NUM_PREDICT_STANDARD,
        temperature=0.55 if not is_voice else 0.35,
        num_ctx=DEFAULT_NUM_CTX,
        requires_llm=True,
        cloud_authorized=cloud_ok,
        reason=f"Standard conversational profile (local={selected_local}; cloud={cloud_reason}).",
    )

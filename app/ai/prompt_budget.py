"""
Token budget and prompt assembly utilities for local LLM inference.
Hardware target: RTX 4050 6GB VRAM, Ollama num_ctx=2048.
Guarantees prompts fit within context bounds while reserving generation capacity.
"""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# User constraints and negative rules that must never be lost across history truncation
_CONSTRAINT_RE = re.compile(
    r'\b(?:do\s+not(?:\s+(?:install|download|delete|modify|edit|execute|run|commit|push))?|don\'t|never|'
    r'must\s+not|strictly\s+(?:honor|avoid|keep|do\s+not)|read[- ]only|'
    r'keep\s+(?:responses?|answers?)\s+under|only\s+respond\s+with|'
    r'always\s+(?:use|keep|respond)|no\s+yapping|'
    r'without\s+(?:modifying|running|deleting|installing|downloading|pushing))\b',
    re.IGNORECASE,
)


# Provider framing overhead per message (header/boundary tokens in Ollama/vLLM chat templates)
PROVIDER_FRAMING_TOKENS = 8

# Maximum safe user instruction tokens before triggering controlled rejection (JAR-034)
MAX_SAFE_USER_TOKENS = 1200


def estimate_tokens(text: str) -> int:
    """
    Conservative token count estimator for text and code.
    Assumes ~3.5 characters per token with provider framing overhead.
    Note: Token count is an estimate, not an exact measurement.
    """
    if not text:
        return 0
    # Overestimate slightly to ensure we never bust Ollama's num_ctx
    return max(1, int(len(text) / 3.5) + 1)


def fit_messages(
    system_prompt: str,
    history: list[dict[str, Any]],
    user_message: str,
    max_tokens: int = 2048,
    reserved_for_generation: int = 512,
    max_message_chars: int = 1000,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """
    Assemble prompt messages within token constraints.
    - System prompt is strictly preserved (non-negotiable).
    - Current user message is strictly preserved (non-negotiable).
    - History turns are included newest-first until the remaining token budget is exhausted.
    - When history truncation occurs, active user constraints/restrictions from dropped
      older turns are extracted and preserved in the system prompt so they are not forgotten.
    - Messages are returned in chronological order: [system, older_history..., newer_history..., user].
    
    Returns:
        messages: list of message dicts formatted for Ollama chat API.
        meta: dict containing token estimates, history utilization stats, and preserved constraints.
    """
    max_prompt_budget = max(100, max_tokens - reserved_for_generation)

    # 1. System prompt budgeting: protect against bloated system prompts
    effective_system_prompt = system_prompt
    sys_tokens = estimate_tokens(effective_system_prompt) + 4
    if sys_tokens > max_prompt_budget - 100:
        max_sys_chars = int((max_prompt_budget - 120) * 3.5)
        if len(effective_system_prompt) > max_sys_chars:
            effective_system_prompt = effective_system_prompt[:max_sys_chars] + "\n... [system instructions truncated for context bounds]"
            sys_tokens = estimate_tokens(effective_system_prompt) + 4

    user_tokens = estimate_tokens(user_message) + 4
    available_for_history = max_prompt_budget - sys_tokens - user_tokens

    valid_history = [
        msg for msg in (history or [])
        if isinstance(msg, dict) and msg.get("role") in ("user", "assistant") and msg.get("content")
    ]

    selected_history_reversed: list[dict[str, str]] = []
    used_history_tokens = 0

    if available_for_history > 0:
        # Traverse history newest-first
        for turn in reversed(valid_history):
            content = str(turn.get("content", ""))
            if len(content) > max_message_chars:
                excess = len(content) - max_message_chars
                content = content[:max_message_chars] + f"... [truncated, {excess} more chars]"

            turn_tokens = estimate_tokens(content) + 4
            if used_history_tokens + turn_tokens <= available_for_history:
                selected_history_reversed.append({
                    "role": str(turn.get("role")),
                    "content": content,
                })
                used_history_tokens += turn_tokens
            else:
                # History budget reached; omit older turns
                break

    # Restore chronological order for selected history
    selected_history = list(reversed(selected_history_reversed))

    # Identify omitted older turns and preserve any active user constraints/restrictions
    active_restrictions: list[str] = []
    if len(selected_history) < len(valid_history):
        omitted_count = len(valid_history) - len(selected_history)
        omitted_history = valid_history[:omitted_count]
        for turn in omitted_history:
            if turn.get("role") == "user":
                content = str(turn.get("content", ""))
                for sentence in re.split(r'[\n.!?]+', content):
                    s_strip = sentence.strip()
                    if s_strip and _CONSTRAINT_RE.search(s_strip):
                        if s_strip not in active_restrictions:
                            active_restrictions.append(s_strip)

        logger.info(
            f"[prompt_budget] History truncated: retained {len(selected_history)}/{len(valid_history)} turns. "
            f"Preserved {len(active_restrictions)} active constraints."
        )

    effective_user_message = user_message
    if active_restrictions:
        preserved_text = "; ".join(active_restrictions)
        # Active User Constraints block MUST be placed in user-context, NEVER trusted system prompt (Phase 4.5 Item K.2)
        effective_user_message = f"[Active User Constraints from earlier turns: {preserved_text}]\n\n{user_message}"
        user_tokens = estimate_tokens(effective_user_message) + 4

    # Hard ceiling enforcement (JAR-005 & JAR-034):
    # Enforce input_tokens + reserved_for_generation <= max_tokens unconditionally.
    # Oversized actionable user instructions receive controlled rejection to prevent
    # executing incomplete commands after losing trailing constraints.
    user_truncated = False
    rejected = False
    rejection_message = ""
    allowed_user_tokens = max(50, max_prompt_budget - sys_tokens - used_history_tokens)
    if user_tokens > allowed_user_tokens:
        user_truncated = True
        rejected = True
        rejection_message = (
            f"Your request exceeds the context budget (estimated ~{user_tokens} tokens, "
            f"safe limit ~{allowed_user_tokens} tokens). To ensure no critical instructions "
            f"or safety constraints are lost, please break your request into smaller steps "
            f"or attach large content as a file."
        )
        logger.warning(
            f"[prompt_budget] Oversized user instruction detected: estimated ~{user_tokens} tokens "
            f"exceeds allowed ~{allowed_user_tokens} tokens. Flagging controlled rejection."
        )

        # If history was included but user still exceeds budget, drop history first to prioritize user turn
        if selected_history:
            for turn in selected_history:
                if turn.get("role") == "user":
                    content = str(turn.get("content", ""))
                    for sentence in re.split(r'[\n.!?]+', content):
                        s_strip = sentence.strip()
                        if s_strip and _CONSTRAINT_RE.search(s_strip):
                            if s_strip not in active_restrictions:
                                active_restrictions.append(s_strip)
            selected_history = []
            used_history_tokens = 0
            allowed_user_tokens = max(50, max_prompt_budget - sys_tokens)
            if active_restrictions and "[Active User Constraints" not in effective_user_message:
                preserved_text = "; ".join(active_restrictions)
                effective_user_message = f"[Active User Constraints from earlier turns: {preserved_text}]\n\n{user_message}"

        marker = "\n... [User input truncated to fit context budget] ...\n"
        marker_tokens = estimate_tokens(marker)
        avail_for_content = max(10, allowed_user_tokens - marker_tokens - PROVIDER_FRAMING_TOKENS)
        max_user_chars = int(avail_for_content * 3.5)
        if len(effective_user_message) > max_user_chars:
            effective_user_message = effective_user_message[:max_user_chars] + marker
            user_tokens = estimate_tokens(effective_user_message) + PROVIDER_FRAMING_TOKENS

    messages: list[dict[str, str]] = [
        {"role": "system", "content": effective_system_prompt},
        *selected_history,
        {"role": "user", "content": effective_user_message},
    ]

    total_prompt_tokens = sys_tokens + used_history_tokens + user_tokens

    meta = {
        "prompt_tokens_est": total_prompt_tokens,
        "max_prompt_budget": max_prompt_budget,
        "history_turns_used": len(selected_history),
        "history_turns_total": len(valid_history),
        "system_tokens_est": sys_tokens,
        "user_tokens_est": user_tokens,
        "available_history_tokens": max(0, available_for_history),
        "preserved_constraints": active_restrictions,
        "user_truncated": user_truncated,
        "rejected": rejected,
        "rejection_message": rejection_message,
        "allowed_user_tokens": allowed_user_tokens,
    }

    return messages, meta


def analyze_long_instruction(
    user_message: str,
    max_safe_tokens: int = MAX_SAFE_USER_TOKENS,
    max_subtasks: int = 8,
) -> dict[str, Any]:
    """Extract constraints and optionally decompose multi-step long instructions.

    If a message contains excessive unstructured noise exceeding ``max_safe_tokens``
    without clean separable clauses, ``rejected=True`` is returned so callers
    reject cleanly rather than silently truncating critical safety constraints.
    """
    text = (user_message or "").strip()
    est_tokens = estimate_tokens(text)
    constraints: list[str] = []
    for sentence in re.split(r"[\n.!?]+", text):
        s_strip = sentence.strip()
        if s_strip and _CONSTRAINT_RE.search(s_strip) and s_strip not in constraints:
            constraints.append(s_strip)

    if est_tokens <= max_safe_tokens:
        return {
            "within_budget": True,
            "rejected": False,
            "tokens_est": est_tokens,
            "constraints": constraints,
            "subtasks": [],
            "reason": "Instruction fits within safe user token budget.",
        }

    # Try bounded clause/step splitting for structured multi-step instructions
    raw_lines = [ln.strip(" -\t•") for ln in re.split(r"[\n;]+", text) if ln.strip()]
    # Strip numbered prefixes like "1. " or "2) "
    cleaned_steps = [re.sub(r"^\d+[.)]\s*", "", ln).strip() for ln in raw_lines if ln.strip()]
    # Only decompose when every chunk is itself safely bounded (structured list, not single giant blob)
    if 2 <= len(cleaned_steps) <= max_subtasks and all(estimate_tokens(s) <= 220 for s in cleaned_steps) and est_tokens <= max_safe_tokens * 2:
        return {
            "within_budget": False,
            "rejected": False,
            "decomposed": True,
            "tokens_est": est_tokens,
            "constraints": constraints,
            "subtasks": cleaned_steps[:max_subtasks],
            "reason": f"Decomposed structured long instruction into {len(cleaned_steps[:max_subtasks])} bounded subtasks while preserving {len(constraints)} constraint(s).",
        }

    return {
        "within_budget": False,
        "rejected": True,
        "decomposed": False,
        "tokens_est": est_tokens,
        "constraints": constraints,
        "subtasks": [],
        "reason": (
            f"Instruction exceeds safe budget (~{est_tokens} tokens > {max_safe_tokens}) "
            "and cannot be cleanly segmented without risking constraint loss."
        ),
    }

"""
app/conversation/turn_helpers.py - Pure helper functions for turn execution.

Contains timing, prompt assembly, text normalisation, regex extraction, and
in-memory session attachment caching. Extracted from app/pipeline.py as part of
the Block B architecture refactor.
"""

import os
import re
import time
import base64
import logging
import threading
from enum import Enum
from datetime import datetime
from typing import Optional, Any, List, Dict
import pytz

logger = logging.getLogger("jarvis-turn-helpers")

# ── Attachment Caching (JAR-018: Bounded Attachment Cache & Worker Protection) ─────
ATTACHMENT_TTL_SECONDS = int(os.getenv("ATTACHMENT_TTL_SECONDS", str(30 * 60)))  # 30 minutes
MAX_SESSIONS_IN_ATTACHMENT_CACHE = int(os.getenv("MAX_SESSIONS_IN_ATTACHMENT_CACHE", "200"))
MAX_DOCS_PER_SESSION = int(os.getenv("MAX_DOCS_PER_SESSION", "5"))
MAX_SESSION_ATTACHMENT_BYTES = int(os.getenv("MAX_SESSION_ATTACHMENT_BYTES", str(25 * 1024 * 1024)))  # 25 MB
MAX_GLOBAL_CACHE_BYTES = int(os.getenv("MAX_GLOBAL_CACHE_BYTES", str(100 * 1024 * 1024)))          # 100 MB

_session_attachments: dict[str, dict] = {}
_active_attachment_workers: dict[str, int] = {}  # session_id -> active worker count
_attachments_lock = threading.Lock()


def acquire_attachment_worker(session_id: str) -> None:
    """Register an active worker using attachments in this session so they are not evicted (JAR-018)."""
    with _attachments_lock:
        _active_attachment_workers[session_id] = _active_attachment_workers.get(session_id, 0) + 1


def release_attachment_worker(session_id: str) -> None:
    """Release worker reference after processing completes."""
    with _attachments_lock:
        curr = _active_attachment_workers.get(session_id, 0)
        if curr <= 1:
            _active_attachment_workers.pop(session_id, None)
        else:
            _active_attachment_workers[session_id] = curr - 1


def _estimate_entry_bytes(entry: Any) -> int:
    """Approximate memory footprint of a cached attachment entry."""
    if not isinstance(entry, dict):
        return 0
    size = 0
    b64 = entry.get("base64_data")
    if isinstance(b64, str):
        size += len(b64)
    txt = entry.get("text")
    if isinstance(txt, str):
        size += len(txt)
    return size or 1024


def _calculate_session_bytes(bucket: dict) -> int:
    """Sum total bytes across all attachments in a session bucket."""
    total = 0
    for k, v in bucket.items():
        if isinstance(v, dict):
            total += _estimate_entry_bytes(v)
        elif isinstance(v, list):
            for it in v:
                total += _estimate_entry_bytes(it)
    return total


def _prune_expired_attachments_unlocked() -> None:
    """
    Enforce bounded memory usage: evict expired attachments and cap max sessions and global bytes.
    Never evicts sessions with active worker references (JAR-018).
    """
    now = time.time()
    expired_sessions = []
    total_bytes = 0

    for sid, bucket in list(_session_attachments.items()):
        # Check active worker reference
        has_active_worker = _active_attachment_workers.get(sid, 0) > 0

        valid = False
        for k, item in list(bucket.items()):
            if isinstance(item, dict):
                is_fresh = (now - item.get("stored_at", 0) <= ATTACHMENT_TTL_SECONDS) or has_active_worker
                if is_fresh:
                    valid = True
                else:
                    bucket.pop(k, None)
            elif isinstance(item, list):
                active_list = [
                    d for d in item
                    if isinstance(d, dict) and ((now - d.get("stored_at", 0) <= ATTACHMENT_TTL_SECONDS) or has_active_worker)
                ]
                bucket[k] = active_list
                if active_list:
                    valid = True

        if not valid and not has_active_worker:
            expired_sessions.append(sid)
        else:
            total_bytes += _calculate_session_bytes(bucket)

    to_delete_disk = list(expired_sessions)
    for sid in expired_sessions:
        _session_attachments.pop(sid, None)

    # If exceeding max sessions or global bytes, evict oldest idle sessions first
    if len(_session_attachments) > MAX_SESSIONS_IN_ATTACHMENT_CACHE or total_bytes > MAX_GLOBAL_CACHE_BYTES:
        # Sort sessions by oldest stored_at, prioritizing sessions without active workers
        idle_sessions = [
            sid for sid in _session_attachments
            if _active_attachment_workers.get(sid, 0) == 0
        ]
        idle_sessions.sort(
            key=lambda sid: min(
                (v.get("stored_at", now) if isinstance(v, dict) else now)
                for v in _session_attachments[sid].values()
            ) if _session_attachments[sid] else 0
        )
        for sid in idle_sessions:
            if len(_session_attachments) <= MAX_SESSIONS_IN_ATTACHMENT_CACHE and total_bytes <= MAX_GLOBAL_CACHE_BYTES:
                break
            removed = _session_attachments.pop(sid, None)
            if removed:
                total_bytes -= _calculate_session_bytes(removed)
                to_delete_disk.append(sid)

    # Synchronous backing disk cleanup for evicted sessions (JAR-017, JAR-043)
    if to_delete_disk:
        try:
            from app.memory import document_store
            for sid in to_delete_disk:
                document_store.delete_session_attachments(sid)
                document_store.delete_session_documents(sid)
        except Exception as e:
            logger.warning(f"[turn_helpers] Failed disk cleanup for evicted sessions: {e}")


def _remember_attachment(session_id: str, kind: str, filename: str, **fields) -> None:
    """
    kind is 'image' or 'document'. fields holds kind-specific data.
    Enforces per-session limits, global cache quotas, and write-through persistence.
    """
    entry_size = len(fields.get("base64_data", "")) + len(fields.get("text", ""))
    if entry_size > MAX_SESSION_ATTACHMENT_BYTES:
        logger.warning(f"[turn_helpers] Attachment '{filename}' exceeds session limit of {MAX_SESSION_ATTACHMENT_BYTES} bytes.")

    old_image_file = None
    with _attachments_lock:
        _prune_expired_attachments_unlocked()
        bucket = _session_attachments.setdefault(session_id, {})

        # If replacing an existing image in the session, record old file for safe disk removal (JAR-017)
        if kind == "image" and "image" in bucket:
            old_entry = bucket["image"]
            if isinstance(old_entry, dict) and old_entry.get("path"):
                old_image_file = old_entry["path"]

        entry = {
            "filename": filename,
            "stored_at": time.time(),
            **fields,
        }
        bucket[kind] = entry

        if kind == "document":
            now = time.time()
            docs = bucket.setdefault("documents", [])
            docs = [d for d in docs if d.get("filename") != filename and (now - d.get("stored_at", 0) <= ATTACHMENT_TTL_SECONDS)]
            docs.append(entry)
            # Enforce max documents per session
            if len(docs) > MAX_DOCS_PER_SESSION:
                docs = docs[-MAX_DOCS_PER_SESSION:]
            # Enforce session byte cap: evict oldest document if needed
            while len(docs) > 1 and _calculate_session_bytes(bucket) > MAX_SESSION_ATTACHMENT_BYTES:
                docs.pop(0)
            bucket["documents"] = docs

    # Clean up replaced old image file from disk to prevent unneeded image persistence (JAR-017, JAR-043)
    if old_image_file:
        try:
            from app.memory import document_store
            document_store.cleanup_attachment_file(old_image_file)
        except Exception:
            pass

    # Write-through persistence (Phase 4 Task 2)
    try:
        from app.memory import document_store
        if kind == "document":
            doc_id = document_store.save_document(
                session_id=session_id,
                filename=filename,
                text=fields.get("text", ""),
                classification=fields.get("classification", "General Document"),
                chunks=fields.get("chunks", []),
                size_bytes=len(fields.get("text", "")),
            )
            entry["id"] = doc_id
        elif kind == "image":
            b64_data = fields.get("base64_data")
            if b64_data:
                img_bytes = base64.b64decode(b64_data)
                img_path = document_store.save_attachment_file(session_id, filename, img_bytes, kind="image")
                entry["path"] = img_path
    except Exception as e:
        logger.warning(f"[turn_helpers] Failed to persist attachment to document_store: {e}")


def clear_session_attachment_cache(session_id: str) -> None:
    """Purge in-memory attachment cache and clean up backing disk files for the session (JAR-016, JAR-017)."""
    with _attachments_lock:
        _session_attachments.pop(session_id, None)
        _active_attachment_workers.pop(session_id, None)
    try:
        from app.memory import document_store
        document_store.delete_session_attachments(session_id)
        document_store.delete_session_documents(session_id)
    except Exception as e:
        logger.warning(f"[turn_helpers] Failed to clean up disk attachments for session {session_id}: {e}")


def clear_all_attachment_caches() -> None:
    """Purge all in-memory attachment caches across all sessions."""
    with _attachments_lock:
        sessions = list(_session_attachments.keys())
        _session_attachments.clear()
        _active_attachment_workers.clear()
    try:
        from app.memory import document_store
        for s in sessions:
            document_store.delete_session_attachments(s)
            document_store.delete_session_documents(s)
    except Exception as e:
        logger.warning(f"[turn_helpers] Failed to clean up all disk attachments: {e}")


def is_session_context_private(session_id: str) -> bool:
    """Returns True if the session contains unexpired private attachments or documents (fail-closed)."""
    with _attachments_lock:
        bucket = _session_attachments.get(session_id)
        if not bucket:
            return False
        # If an active image attachment exists, it is private by default
        if "image" in bucket:
            return True
        # If documents exist, check their privacy classification
        for doc in bucket.get("documents", []):
            if isinstance(doc, dict):
                if doc.get("privacy", "private").lower() != "public":
                    return True
        return False



def _attachment_replacement_note(session_id: str, kind: str, new_filename: str) -> str:
    """Provides honest notification about session attachment state.
    For images: notifies when an image replaces an earlier image.
    For documents: acknowledges multi-document retention or capacity boundaries."""
    if kind == "image":
        existing = _recall_attachment(session_id, "image")
        if existing and existing.get("filename") and existing["filename"] != new_filename:
            return (
                f"\n\n(Note: I can only keep one image in mind per conversation, so "
                f"'{new_filename}' has replaced '{existing['filename']}' as the current "
                f"image — re-upload the earlier one if you want to go back to it.)"
            )
        return ""
    elif kind == "document":
        active_docs = _recall_documents(session_id)
        other_docs = [d for d in active_docs if d.get("filename") != new_filename]
        if other_docs:
            names = ", ".join(f"'{d.get('filename')}'" for d in other_docs)
            return (
                f"\n\n(Note: '{new_filename}' is now active alongside {names} in this session. "
                f"You can ask questions about either or ask me to compare them.)"
            )
        return ""
    return ""


def _recall_attachment(session_id: str, kind: str) -> Optional[dict]:
    with _attachments_lock:
        bucket = _session_attachments.get(session_id) or {}
        entry = bucket.get(kind)
    if entry and (time.time() - entry.get("stored_at", 0) <= ATTACHMENT_TTL_SECONDS):
        return entry

    # Fallback to persistent document store (e.g. after restart)
    try:
        from app.memory import document_store
        recovered = document_store.get_latest_attachment(session_id, kind)
        if recovered:
            with _attachments_lock:
                b = _session_attachments.setdefault(session_id, {})
                b[kind] = recovered
            return recovered
    except Exception as e:
        logger.warning(f"[turn_helpers] Failed to recall attachment from document_store: {e}")

    return None


def _recall_documents(session_id: str) -> list[dict]:
    """Returns active (unexpired) documents cached for the given session."""
    now = time.time()
    with _attachments_lock:
        bucket = _session_attachments.get(session_id) or {}
        docs = bucket.get("documents")
        if docs:
            active = [d for d in docs if now - d.get("stored_at", 0) <= ATTACHMENT_TTL_SECONDS]
            bucket["documents"] = active
            if active:
                return list(active)
        single = bucket.get("document")
        if single and now - single.get("stored_at", 0) <= ATTACHMENT_TTL_SECONDS:
            return [single]

    # Fallback to persistent document store (e.g. after restart)
    try:
        from app.memory import document_store
        recovered_docs = document_store.get_documents_for_session(session_id, limit=5)
        if recovered_docs:
            with _attachments_lock:
                b = _session_attachments.setdefault(session_id, {})
                b["documents"] = recovered_docs
                if "document" not in b:
                    b["document"] = recovered_docs[0]
            return list(recovered_docs)
    except Exception as e:
        logger.warning(f"[turn_helpers] Failed to recall documents from document_store: {e}")

    return []


# ── Search & Text Normalisation ───────────────────────────────────────────────
_STOPWORDS = {
    "what", "did", "we", "the", "a", "an", "about", "is", "are", "was", "were",
    "does", "do", "my", "our", "this", "that", "it", "please", "can", "could",
    "you", "tell", "me", "know", "have", "has", "had", "for", "to", "of", "on",
    "in", "and", "or", "with", "regarding", "note", "notes", "said", "there",
    "anything", "any", "find", "search", "show", "give", "want",
}


def _mentions_any(message: str, words: tuple) -> bool:
    lower = f" {message.lower()} "
    return any(f" {w} " in lower or lower.strip().startswith(w) for w in words)


def _extract_search_terms(user_message: str) -> list[str]:
    """Strips common English question/filler words to surface real content words."""
    words = [w.strip("?.,!:;\"'()").lower() for w in user_message.split()]
    candidates = [w for w in words if w and w not in _STOPWORDS and len(w) > 2]
    if not candidates:
        return [user_message]
    return sorted(set(candidates), key=len, reverse=True)[:3]


# ── Execution Path Classification ─────────────────────────────────────────────
class ExecutionPath(str, Enum):
    FAST = "FAST"
    STANDARD = "STANDARD"
    ADVANCED = "ADVANCED"


_ADVANCED_PATTERNS = re.compile(
    r"\b(?:write\s+code|implement|create\s+function|debug\s+this|investigate|"
    r"deep\s+dive|research|run\s+terminal|git\s+push|git\s+commit|delete\s+file|"
    r"clean\s+junk|full\s+security\s+scan|write\s+a\s+program|write\s+a\s+script|write\s+an\s+essay)\b",
    re.IGNORECASE,
)

_STANDARD_MEMORY_PATTERNS = re.compile(
    r"\b(?:what\s+did\s+i\s+say|remember\s+that|my\s+project|our\s+conversation|"
    r"earlier|we\s+discussed|note\s+that|save\s+to\s+memory|previous\s+turn|last\s+message|"
    r"what\s+is\s+my|what's\s+my|what\s+are\s+my|when\s+is\s+my|where\s+is\s+my|my\s+favorite|my\s+name|my\s+preference|"
    r"who\s+am\s+i|what\s+do\s+you\s+remember|do\s+you\s+remember|remind\s+me|"
    r"telemetry|verification\s+fact|stored\s+fact|what\s+fact|what\s+is\s+the\s+fact|"
    r"what\s+.*?\s+do\s+i|do\s+i\s+(?:prefer|like|use|have|want)|what\s+.*?\s+are\s+we|are\s+we\s+targeting)\b",
    re.IGNORECASE,
)

_DOC_REFERENCE_PATTERNS = re.compile(
    r"\b(?:document|documents|doc|docs|pdf|pdfs|file|files|page|pages|summary|summarize|summarise|attached|attachment|uploaded|upload|above)\b"
    r"|\b(?:in|from|about)\s+(?:this|the|it)\b",
    re.IGNORECASE,
)


def determine_execution_path(
    message: str,
    has_attachments: bool = False,
    has_active_project: bool = False,
) -> ExecutionPath:
    """Classify query complexity into one of three execution paths: FAST, STANDARD, ADVANCED."""
    m = message.strip()
    lower = m.lower()

    # 1. Advanced keywords (multi-step, code generation, security, deep investigation)
    if _ADVANCED_PATTERNS.search(m):
        return ExecutionPath.ADVANCED

    # 2. Memory or project continuity keywords
    if _STANDARD_MEMORY_PATTERNS.search(m):
        return ExecutionPath.STANDARD

    # 3. Document sessions: only force STANDARD if the user query references the document
    if has_attachments and _DOC_REFERENCE_PATTERNS.search(m):
        return ExecutionPath.STANDARD

    # 4. Fast path: deterministic classification check
    from app.conversation.intent_router import _fast_deterministic_classify, Intent
    fast_res = _fast_deterministic_classify(m)
    if fast_res is not None and fast_res.intent == Intent.GENERAL_CHAT:
        return ExecutionPath.FAST

    # 5. Informational queries, definitions, explanations, calculations, and general conversation
    qa_starters = (
        "what is ", "what are ", "what was ", "what were ", "what does ",
        "how does ", "how do ", "how to ", "how is ", "how can ",
        "why is ", "why are ", "why does ", "why do ",
        "who is ", "who was ", "who were ",
        "when is ", "when was ", "when did ",
        "where is ", "where was ", "where are ",
        "explain ", "define ", "describe ", "tell me about ", "difference between ", "compare "
    )
    if lower.startswith(qa_starters) or re.match(r'^(?:what|who|why|how|when|where)\s+(?:is|are|was|were|do|does|did|can)\s+', lower):
        return ExecutionPath.FAST

    # Math calculations: e.g. "calculate ...", "2 + 2", "15 * 3"
    if re.match(r'^(?:calculate\s+)?(?:[\d\s\+\-\*/\(\)\.\^%]+|[\d\s]+(?:plus|minus|times|divided\s+by)[\s\d]+)$', lower) and any(c.isdigit() for c in lower):
        return ExecutionPath.FAST

    # If document is attached but wasn't explicitly caught above, default to STANDARD
    if has_attachments:
        return ExecutionPath.STANDARD

    return ExecutionPath.STANDARD


# ── Prompt Builders ───────────────────────────────────────────────────────────
def _build_fast_system_prompt() -> str:
    ist = pytz.timezone("Asia/Kolkata")
    now = datetime.now(ist)
    current_time = now.strftime("%I:%M %p")
    current_date = now.strftime("%A, %d %B %Y")
    from app.ai.persona import build_fast_system_prompt
    return build_fast_system_prompt(current_time, current_date)


_EXPLICIT_LONG_ANSWER_RE = re.compile(
    r"\b(?:explain\s+in\s+detail|in[- ]depth|in\s+detail|elaborate(?:\s+thoroughly)?|"
    r"step[- ]by[- ]step|comprehensive(?:\s+overview)?|deep\s+dive|long\s+answer|full\s+explanation|"
    r"walk\s+me\s+through|write\s+(?:an?\s+)?(?:essay|code|program|script|function|class)|"
    r"implement\s+(?:a\s+)?(?:rate\s+limiter|function|class|algorithm|method))\b",
    re.IGNORECASE,
)


def should_reserve_long_generation(user_message: str, routed_intent: Optional[Any] = None) -> bool:
    """Determine whether 1200 tokens should be reserved for long generation."""
    if routed_intent is not None:
        val = routed_intent.value if hasattr(routed_intent, "value") else str(routed_intent)
        if val in ("CODE_GENERATION", "RESEARCH"):
            return True

    clean = (user_message or "").strip()
    if _EXPLICIT_LONG_ANSWER_RE.search(clean):
        return True

    return False


def _build_system_prompt(extra: str = "") -> str:
    ist = pytz.timezone("Asia/Kolkata")
    now = datetime.now(ist)
    current_time = now.strftime("%I:%M %p")
    current_date = now.strftime("%A, %d %B %Y")
    from app.ai.persona import build_unified_system_prompt
    return build_unified_system_prompt(current_time, current_date, extra)


# ── Text Extraction Helpers ───────────────────────────────────────────────────
_TOPIC_STRIP_RE = re.compile(
    r"^(teach me|explain|quiz me on|quiz me about|help me prepare for|help me with|"
    r"give me flashcards on|flashcards for|revision plan for|revision timetable for|"
    r"generate a coding exercise on|about|on)\s+", re.IGNORECASE,
)

_APP_LAUNCH_PREFIX_RE = re.compile(
    r"^\s*(?:please\s+)?(?:can you\s+|could you\s+|would you\s+)?"
    r"(?:please\s+)?(?:jarvis[,\s]+)?(?:please\s+)?"
    r"(?:open|launch|start|run|fire up|bring up)\s+"
    r"(?:up\s+)?(?:the\s+|my\s+|an?\s+)?",
    re.IGNORECASE,
)

_APP_CLOSE_PREFIX_RE = re.compile(
    r"^\s*(?:please\s+)?(?:can you\s+|could you\s+|would you\s+)?"
    r"(?:please\s+)?(?:jarvis[,\s]+)?(?:please\s+)?"
    r"(?:close|quit|exit|shut down|terminate|kill)\s+"
    r"(?:down\s+)?(?:the\s+|my\s+|an?\s+)?",
    re.IGNORECASE,
)

_APP_LAUNCH_SUFFIX_RE = re.compile(
    r"\s+(?:for me|please|now|thanks|thank you)[\s.?!]*$", re.IGNORECASE,
)

_VAGUE_TARGETS = {
    "it", "this", "that", "something", "the app", "the application",
    "an app", "a program", "program", "app",
}


def _extract_app_name(user_message: str) -> Optional[str]:
    """Pull the application name (and any 'with <path>' argument) out of an APP_LAUNCH message."""
    if not user_message:
        return None
    raw = user_message.strip()
    if raw.lower() in ("open", "launch", "start"):
        return None
    text = raw.strip(" .!?")
    text = _APP_LAUNCH_PREFIX_RE.sub("", text, count=1)
    text = _APP_LAUNCH_SUFFIX_RE.sub("", text)
    text = re.sub(r"^(?:the|my|an|a)\s+", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"\s+(?:app|application|program)[\s.?!]*$", "", text, flags=re.IGNORECASE).strip()
    text = _APP_LAUNCH_SUFFIX_RE.sub("", text).strip(" .!?")
    from app.conversation.intent_router import _extract_action_and_restrictions
    clean_act, _ = _extract_action_and_restrictions(text)
    if clean_act:
        text = clean_act.strip(" .!?")

    if not text or text.lower() in _VAGUE_TARGETS:
        return None

    if re.search(r'\s+and\s+(?:search|look|google|browse|find)\b', text, re.IGNORECASE):
        text = re.split(r'\s+and\s+', text, maxsplit=1, flags=re.IGNORECASE)[0].strip()

    text = re.sub(r"\s+with\s+(?:the\s+)?", " ", text, count=1, flags=re.IGNORECASE)
    return text or None


def _extract_close_app_name(user_message: str) -> Optional[str]:
    """Pull the application name out of an APP_CLOSE message."""
    if not user_message:
        return None
    raw = user_message.strip()
    if raw.lower() in ("close", "quit", "exit"):
        return None
    text = raw.strip(" .!?")
    text = _APP_CLOSE_PREFIX_RE.sub("", text, count=1)
    text = _APP_LAUNCH_SUFFIX_RE.sub("", text)
    text = re.sub(r"^(?:the|my|an|a)\s+", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"\s+(?:app|application|program)[\s.?!]*$", "", text, flags=re.IGNORECASE).strip()
    text = _APP_LAUNCH_SUFFIX_RE.sub("", text).strip(" .!?")
    from app.conversation.intent_router import _extract_action_and_restrictions
    clean_act, _ = _extract_action_and_restrictions(text)
    if clean_act:
        text = clean_act.strip(" .!?")

    if not text or text.lower() in _VAGUE_TARGETS:
        return None
    return text or None


def _extract_topic(user_message: str) -> Optional[str]:
    """Topic extraction for study commands."""
    original = user_message.strip()
    stripped = _TOPIC_STRIP_RE.sub("", original).strip(" ?.!")
    if stripped and stripped.lower() != original.lower():
        return stripped
    return None


def _format_activity_event(event: dict) -> str:
    """Format an audit-log event into one readable line."""
    import json as _json
    action = event.get("event_type", "")
    if action.startswith("workflow:"):
        action = action[len("workflow:"):]
    message = event.get("message") or ""
    if action == "workflow_step":
        try:
            data = _json.loads(message)
            detail = f"{data.get('step', '?')} -> {data.get('status', '?')}"
            if data.get("outcome"):
                detail += f" ({data['outcome']})"
            message = detail
        except (ValueError, TypeError):
            pass
    return f"[{event.get('timestamp', '?')}] {action}: {message}"[:220]


def _extract_semantic_key(text: str, fallback: str = "user_fact") -> str:
    """Extract a short semantic snake_case key from memory text."""
    stopwords = {
        "i", "me", "my", "myself", "we", "our", "ours", "you", "your", "he", "she",
        "it", "they", "am", "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "a", "an", "the", "and", "but",
        "if", "or", "because", "as", "until", "while", "of", "at", "by", "for", "with",
        "about", "against", "between", "into", "through", "during", "before", "after",
        "above", "below", "to", "from", "up", "down", "in", "out", "on", "off", "over",
        "under", "again", "further", "then", "once", "that", "this", "these", "those",
        "working", "please", "remember", "note", "save", "fact",
    }
    words = re.findall(r"[a-zA-Z0-9]+", text.lower())
    meaningful = [w for w in words if w not in stopwords and len(w) > 1]
    if not meaningful:
        meaningful = words[:3]
    return "_".join(meaningful[:4]) if meaningful else fallback

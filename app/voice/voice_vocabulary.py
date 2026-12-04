"""
J.A.R.V.I.S. Voice Vocabulary & Technical Speech Normalizer
===========================================================
Provides a domain-specific technical vocabulary lexicon for STT contextual
prompting (Groq / Whisper) and a targeted transcript normalizer that corrects
common phonetic substitutions (e.g. "fast epili" -> "FastAPI",
"a llama" -> "Ollama", "app slash main dot pi" -> "app/main.py") without
corrupting natural language prose.
"""

import asyncio
from dataclasses import dataclass, field
import difflib
import logging
import os
import re
import subprocess
import time
from typing import List, Tuple, Optional, Dict, Any

logger = logging.getLogger("jarvis-voice-vocab")

# Core domain-specific technical vocabulary for STT contextual prompting.
# Whisper uses this prompt to bias its acoustic decoder and language model
# toward rare, domain-specific, and capitalized terminology.
DEFAULT_TECHNICAL_VOCABULARY: List[str] = [
    # Assistant & Core Identity
    "J.A.R.V.I.S.", "JARVIS", "Developer Mode", "Research Mode", "Assistant",
    # Programming Languages
    "Python", "JavaScript", "TypeScript", "Dart", "HTML", "CSS",
    # Frameworks & Libraries
    "FastAPI", "Flutter", "React", "Next.js", "Uvicorn", "PyTest", "SQLite", "PostgreSQL", "Postgres", "MongoDB", "PyMuPDF", "Piper", "faster-whisper",
    "LiveKit", "Docker", "Git", "GitHub", "Pip", "NPM", "Node.js",
    # AI Models & Platforms
    "Ollama", "Qwen", "qwen3.5:4b", "llama3.1:8b", "llama3.2-vision",
    "Groq", "Gemini", "Whisper", "whisper-large-v3-turbo", "CUDA",
    # System & Protocol Terms
    "PRAGMA journal_mode", "WAL", "mTLS", "gRPC", "REST", "WebSocket", "eBPF",
    "VRAM", "RTX 4050", "CPU", "RAM", "GPU", "SSD", "PID", "HTTP", "JSON", "API",
    # Common Development & Assistant Commands
    "VS Code", "Terminal", "PowerShell",
    "git status", "git commit", "git diff", "git log", "git push",
    "pytest -q", "health check", "system events", "audit log", "task list",
    "notifications", "memory retention", "reference resolution",
    # Key Project Files
    "main.py", "app/main.py", "config.py", "agent.py", "tasks.py",
    "memory.py", "requirements.txt", "startup.bat",
]

# ── Dynamic Context-Driven STT Prompting (Task 4) ────────────────────
_STT_PROMPT_CACHE: Dict[str, Any] = {
    "timestamp": 0.0,
    "prompt": "",
}


_PROJECT_FILES_CACHE: Dict[Tuple[str, int], Tuple[float, List[str]]] = {}
_PROJECT_FILES_CACHE_TTL_S = 30.0


def get_git_branch() -> str:
    """Return active git branch safely (fast .git/HEAD read before subprocess fallback)."""
    try:
        head_path = os.path.join(os.getcwd(), ".git", "HEAD")
        if os.path.exists(head_path):
            with open(head_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if content.startswith("ref: refs/heads/"):
                    return content[len("ref: refs/heads/"):]
    except Exception:
        pass
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "main"


def get_project_files(max_files: int = 60, *, force_refresh: bool = False) -> List[str]:
    """Scan workspace for project files (excluding build/cache/venv dirs) with bounded short TTL cache."""
    root = os.path.abspath(os.getcwd())
    cache_key = (root, max_files)
    now = time.monotonic()
    if not force_refresh and cache_key in _PROJECT_FILES_CACHE:
        cached_at, cached_list = _PROJECT_FILES_CACHE[cache_key]
        if now - cached_at < _PROJECT_FILES_CACHE_TTL_S:
            return list(cached_list)

    collected: List[str] = []
    exclude_dirs = {
        ".git", "venv", ".venv", "__pycache__", "node_modules", "brain", ".gemini",
        "reports", "backups", "scratch", "build", ".dart_tool", ".gradle",
        ".pytest_cache", ".ruff_cache", "data", "logs", "models",
    }
    valid_exts = {".py", ".js", ".html", ".css", ".md", ".txt", ".json", ".yaml", ".bat"}
    cap = max_files * 2

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in exclude_dirs]
        for f in filenames:
            ext = os.path.splitext(f)[1].lower()
            if ext in valid_exts:
                rel = os.path.relpath(os.path.join(dirpath, f), root).replace("\\", "/")
                collected.append(rel)
                if len(collected) >= cap:
                    break
        if len(collected) >= cap:
            break

    collected.sort(key=lambda p: (0 if p.startswith("app/") else (1 if "/" not in p else 2), p))
    result = collected[:max_files]
    _PROJECT_FILES_CACHE[cache_key] = (now, result)
    return list(result)


def build_stt_prompt(session_id: Optional[str] = None, *, force_refresh: bool = False) -> str:
    """
    Build dynamic technical STT prompt with strict <= 180 token cap and 60s cache.
    Includes project name, git branch, top modified/active file stems, and dependencies.
    """
    global _STT_PROMPT_CACHE
    now = time.time()
    if not force_refresh and (now - _STT_PROMPT_CACHE["timestamp"] < 60.0) and _STT_PROMPT_CACHE["prompt"]:
        return _STT_PROMPT_CACHE["prompt"]

    branch = get_git_branch()
    files = get_project_files(max_files=40)
    file_stems = [os.path.basename(f) for f in files]

    core_terms = [
        "J.A.R.V.I.S.",
        f"branch {branch}",
        "FastAPI", "Ollama", "Qwen", "qwen3.5:4b", "PyTest", "SQLite",
        "PyMuPDF", "Piper", "faster-whisper", "VRAM", "RTX 4050",
        "PRAGMA journal_mode", "WAL", "mTLS", "gRPC", "eBPF",
        "git status", "git diff", "commit",
    ]

    all_tokens = core_terms + file_stems
    prompt_words: List[str] = []
    char_count = 0
    # Whisper token ceiling is ~224 tokens; 100 words or 650 chars is strictly <= 180 tokens
    for item in all_tokens:
        item_str = item.strip()
        if not item_str:
            continue
        if len(prompt_words) >= 95 or (char_count + len(item_str) + 2) > 650:
            break
        prompt_words.append(item_str)
        char_count += len(item_str) + 2

    assembled = ", ".join(prompt_words)
    _STT_PROMPT_CACHE = {"timestamp": now, "prompt": assembled}
    return assembled


def get_stt_context_prompt(session_id: Optional[str] = None) -> str:
    """Backwards-compatible helper delegating to build_stt_prompt()."""
    return build_stt_prompt(session_id=session_id)


# ── User Voice Correction Persistence (SQLite) ──────────────────────
_CORRECTIONS_CACHE: Dict[str, Any] = {"timestamp": 0.0, "corrections": []}


def init_voice_corrections_db(conn: Optional[Any] = None) -> None:
    """Create voice_corrections table in SQLite DB."""
    should_close = False
    if conn is None:
        from app.memory.memory import get_connection
        conn = get_connection()
        should_close = True
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS voice_corrections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                original TEXT UNIQUE NOT NULL,
                corrected TEXT NOT NULL,
                count INTEGER DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.commit()
    finally:
        if should_close:
            conn.close()


def record_voice_correction(original: str, corrected: str, conn: Optional[Any] = None) -> None:
    """Persist or increment user phonetic correction."""
    if not original or not corrected:
        return
    orig_clean = original.strip().lower()
    corr_clean = corrected.strip()
    should_close = False
    if conn is None:
        from app.memory.memory import get_connection
        conn = get_connection()
        should_close = True
    try:
        init_voice_corrections_db(conn)
        conn.execute("""
            INSERT INTO voice_corrections (original, corrected, count, updated_at)
            VALUES (?, ?, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(original) DO UPDATE SET
                corrected = excluded.corrected,
                count = voice_corrections.count + 1,
                updated_at = CURRENT_TIMESTAMP;
        """, (orig_clean, corr_clean))
        conn.commit()
        # Invalidate cache
        global _CORRECTIONS_CACHE
        _CORRECTIONS_CACHE["timestamp"] = 0.0
    finally:
        if should_close:
            conn.close()


def get_voice_corrections(conn: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Fetch stored user corrections sorted by usage count."""
    should_close = False
    if conn is None:
        from app.memory.memory import get_connection
        conn = get_connection()
        should_close = True
    try:
        init_voice_corrections_db(conn)
        cursor = conn.execute("SELECT id, original, corrected, count, updated_at FROM voice_corrections ORDER BY count DESC, updated_at DESC")
        rows = cursor.fetchall()
        return [
            {
                "id": r["id"],
                "original": r["original"],
                "corrected": r["corrected"],
                "count": r["count"],
                "updated_at": str(r["updated_at"]),
            }
            for r in rows
        ]
    except Exception:
        return []
    finally:
        if should_close:
            conn.close()


def get_cached_corrections() -> List[Dict[str, Any]]:
    global _CORRECTIONS_CACHE
    now = time.time()
    if now - _CORRECTIONS_CACHE["timestamp"] < 30.0:
        return _CORRECTIONS_CACHE["corrections"]
    try:
        corrs = get_voice_corrections()
        _CORRECTIONS_CACHE = {"timestamp": now, "corrections": corrs}
        return corrs
    except Exception:
        return []


# Precise phonetic substitution patterns for common technical misrecognitions.
# Ordered from most specific to least specific.
_PHONETIC_REPLACEMENTS: List[Tuple[re.Pattern, str]] = [
    # 1. Models and AI platforms
    (re.compile(r"\b(?:qn|q\s*and|cue\s*when|q\s*when)\s*3\.5[\s\-]*(?:colon|:)?[\s\-]*4\s*b\b", re.IGNORECASE), "qwen3.5:4b"),
    (re.compile(r"\b(?:qwen|q\s*wen)\s*3\.5\s*(?:colon|:)?\s*4\s*b\b", re.IGNORECASE), "qwen3.5:4b"),
    (re.compile(r"\b(?:llama|lama)\s*3\.1\s*(?:colon|:)?\s*8\s*b\b", re.IGNORECASE), "llama3.1:8b"),
    (re.compile(r"\b(?:llama|lama)\s*3\.2\s*vision\b", re.IGNORECASE), "llama3.2-vision"),
    (re.compile(r"\b(?:a\s*llama|alama|alarma)\b", re.IGNORECASE), "Ollama"),
    (re.compile(r"\b(?:javis|jarvis\s*assistant)\b", re.IGNORECASE), "JARVIS"),
    (re.compile(r"\bjarvis\b", re.IGNORECASE), "JARVIS"),

    # 2. Programming Languages & Frameworks
    (re.compile(r"\b(?:pie\s*thon|pi\s*thon)\b", re.IGNORECASE), "Python"),
    (re.compile(r"\b(?:java\s*script)\b", re.IGNORECASE), "JavaScript"),
    (re.compile(r"\b(?:type\s*script)\b", re.IGNORECASE), "TypeScript"),
    (re.compile(r"\bflatter(?=\s+(?:app|widget|project|code|test|ui|screen|build|framework|dev|frontend|mobile))\b", re.IGNORECASE), "Flutter"),
    (re.compile(r"\b(?:flutter\s*app|fluter)\b", re.IGNORECASE), "Flutter"),
    (re.compile(r"\b(?:re\s*act|react\s*j\s*s|reactjs)\b", re.IGNORECASE), "React"),
    (re.compile(r"\b(?:next\s*j\s*s|nextjs|next\s*dot\s*js)\b", re.IGNORECASE), "Next.js"),
    (re.compile(r"\b(?:fast\s*epili(?:te)?|fastapi-li|fast\s*a\s*pie|fast\s*api)\b", re.IGNORECASE), "FastAPI"),
    (re.compile(r"\b(?:sequel\s*light|sequellite|s\s*q\s*l\s*ite)\b", re.IGNORECASE), "SQLite"),
    (re.compile(r"\b(?:post\s*gres(?:ql)?|post\s*grass|post\s*gray|p\s*g\s*sql)\b", re.IGNORECASE), "PostgreSQL"),
    (re.compile(r"\b(?:mongo\s*d\s*b|mongo\s*de\s*be)\b", re.IGNORECASE), "MongoDB"),
    (re.compile(r"\bpragma\s+journal\s+mode\b", re.IGNORECASE), "PRAGMA journal_mode"),
    (re.compile(r"\bwal\s+(mode|concurrency)\b", re.IGNORECASE), r"WAL \1"),
    (re.compile(r"\b(?:pie\s*test|pi\s*test)\b", re.IGNORECASE), "PyTest"),
    (re.compile(r"\b(?:faster\s*whisper|fast\s*whisper)\b", re.IGNORECASE), "faster-whisper"),

    # 3. Hardware, Platforms & Protocols
    (re.compile(r"\b(nvidia|gpu|with|using|enable)\s+coda\b", re.IGNORECASE), r"\1 CUDA"),
    (re.compile(r"\bcoda(?=\s+(?:cores?|device|memory|driver|toolkit|acceleration|support|kernel|enabled))\b", re.IGNORECASE), "CUDA"),
    (re.compile(r"\b(?:q\s*dah|kooda)\b", re.IGNORECASE), "CUDA"),
    (re.compile(r"\b(?:git\s*hub|get\s*hub)\b", re.IGNORECASE), "GitHub"),
    (re.compile(r"\b(?:v\s*s\s*code|vee\s*ess\s*code|visual\s*studio\s*code)\b", re.IGNORECASE), "VS Code"),
    (re.compile(r"\b(?:web\s*socket|web\s*sockets)\b", re.IGNORECASE), "WebSocket"),
    (re.compile(r"\b(?:a\s*p\s*i|ay\s*pee\s*eye)\b", re.IGNORECASE), "API"),
    (re.compile(r"\b(?:jay\s*son|j\s*son)\b", re.IGNORECASE), "JSON"),
    (re.compile(r"\b(?:term\s*anal|ter\s*min\s*al)\b", re.IGNORECASE), "terminal"),
    (re.compile(r"\b(?:empty\s*ls|m\s*t\s*l\s*s)\b", re.IGNORECASE), "mTLS"),
    (re.compile(r"\b(?:gr\s*pc|g\s*r\s*p\s*c)\b", re.IGNORECASE), "gRPC"),
    (re.compile(r"\b(?:e\s*b\s*p\s*f|abpf)\b", re.IGNORECASE), "eBPF"),
    (re.compile(r"\b(?:we\s*ram|v\s*ram)\b", re.IGNORECASE), "VRAM"),
    (re.compile(r"\brtx\s*4050\b", re.IGNORECASE), "RTX 4050"),

    # 4. Git and Tool commands
    (re.compile(r"\bgit\s+commit\s+dash\s+m\b", re.IGNORECASE), "git commit -m"),
    (re.compile(r"\bpytest\s+dash\s+q\b", re.IGNORECASE), "pytest -q"),
]


def normalize_speech_transcript(raw_text: str) -> str:
    """
    Carefully normalizes spoken code, filenames, and technical terminology
    without corrupting ordinary English prose.

    Examples:
        - "app slash main dot pi" -> "app/main.py"
        - "Inspect test_phase6_remaining_work dot pi" -> "Inspect test_phase6_remaining_work.py"
        - "fast epili with a llama" -> "FastAPI with Ollama"
        - "PRAGMA journal mode" -> "PRAGMA journal_mode"
    """
    if not raw_text or not isinstance(raw_text, str):
        return ""

    t = raw_text

    # Step 0: Apply persisted user phonetic corrections
    try:
        for c in get_cached_corrections():
            orig = c.get("original", "")
            corr = c.get("corrected", "")
            if orig and corr:
                t = re.sub(rf"\b{re.escape(orig)}\b", corr, t, flags=re.IGNORECASE)
    except Exception:
        pass

    # Step 1: Normalize spoken file paths with 'slash' between path segments
    # e.g., "app slash main" -> "app/main", "tests slash voice" -> "tests/voice"
    t = re.sub(
        r"(\b[a-zA-Z0-9_\-\.]+)\s+slash\s+([a-zA-Z0-9_\-\.]+)",
        r"\1/\2",
        t,
        flags=re.IGNORECASE,
    )
    # Repeated slashes if path has 3 segments: "app/voice slash whisper" -> "app/voice/whisper"
    t = re.sub(
        r"(\b[a-zA-Z0-9_\-\./]+)\s+slash\s+([a-zA-Z0-9_\-\.]+)",
        r"\1/\2",
        t,
        flags=re.IGNORECASE,
    )

    # Step 2: Normalize spoken file extensions
    # "dot pi" / "dot pie" / "dot py" -> ".py"
    t = re.sub(r"\bdot\s+(?:pi|pie|py)\b", ".py", t, flags=re.IGNORECASE)
    t = re.sub(r"\bdot\s+(?:js|jay\s*ess)\b", ".js", t, flags=re.IGNORECASE)
    t = re.sub(r"\bdot\s+(?:html|h\s*t\s*m\s*l)\b", ".html", t, flags=re.IGNORECASE)
    t = re.sub(r"\bdot\s+(?:md|em\s*dee)\b", ".md", t, flags=re.IGNORECASE)
    t = re.sub(r"\bdot\s+(?:txt|text)\b", ".txt", t, flags=re.IGNORECASE)
    t = re.sub(r"\bdot\s+(?:json|jay\s*son)\b", ".json", t, flags=re.IGNORECASE)
    t = re.sub(r"\bdot\s+(?:yaml|yml)\b", ".yaml", t, flags=re.IGNORECASE)

    # Fix space before extension e.g. "main .py" -> "main.py"
    t = re.sub(r"([a-zA-Z0-9_\-]+)\s+\.([a-zA-Z0-9]+)", r"\1.\2", t)

    # Step 3: Apply phonetic technical terminology replacements
    for pattern, replacement in _PHONETIC_REPLACEMENTS:
        t = pattern.sub(replacement, t)

    # Step 4: Clean up double spaces while preserving sentence structure
    t = re.sub(r"\s+", " ", t).strip()
    return t


def repair_filenames(text: str, project_files: Optional[List[str]] = None) -> str:
    """
    Repairs spoken filename patterns in text by matching against actual project files.
    Applies exact, basename, and fuzzy matching (cutoff=0.85).
    Replaces only on unique, unambiguous matches.
    """
    if not text or not isinstance(text, str):
        return ""

    if project_files is None:
        project_files = get_project_files(max_files=100)

    if not project_files:
        return text

    t = normalize_speech_transcript(text)

    rel_map: Dict[str, str] = {}
    base_map: Dict[str, List[str]] = {}
    stem_map: Dict[str, List[str]] = {}

    for f in project_files:
        clean_f = f.replace("\\", "/").strip()
        rel_map[clean_f.lower()] = clean_f
        base = os.path.basename(clean_f).lower()
        base_map.setdefault(base, []).append(clean_f)
        stem = os.path.splitext(base)[0].lower()
        stem_map.setdefault(stem, []).append(clean_f)

    # Step 1: Multi-word filename with spaces preceded by action/file keyword
    # e.g. "check local voice service.py" -> "check local_voice_service.py"
    # or "inspect file intent router" -> "inspect file intent_router.py"
    keyword_pat = re.compile(
        r"\b((?:inspect|open|read|check|edit|look\s+at)\s+file|file|inspect|open|read|check|edit|look\s+at|in|from)\s+([a-zA-Z0-9_\-]+(?:\s+[a-zA-Z0-9_\-]+){1,4}(?:\.[a-zA-Z0-9]+)?)\b",
        re.IGNORECASE,
    )

    def _replace_keyword(m: re.Match) -> str:
        kw = m.group(1)
        spoken = m.group(2).strip()
        if "." in spoken:
            base_part, ext_part = spoken.rsplit(".", 1)
            underscored = f"{base_part.lower().replace(' ', '_')}.{ext_part.lower()}"
            if underscored in base_map and len(base_map[underscored]) == 1:
                return f"{kw} {os.path.basename(base_map[underscored][0])}"
            if underscored in rel_map:
                return f"{kw} {rel_map[underscored]}"
        else:
            underscored = spoken.lower().replace(" ", "_")
            py_name = f"{underscored}.py"
            if py_name in base_map and len(base_map[py_name]) == 1:
                return f"{kw} {os.path.basename(base_map[py_name][0])}"
            if underscored in stem_map and len(stem_map[underscored]) == 1:
                return f"{kw} {os.path.basename(stem_map[underscored][0])}"
        return m.group(0)

    t = keyword_pat.sub(_replace_keyword, t)

    # Step 2: Exact and fuzzy filename token replacement
    file_pat = re.compile(
        r"\b([a-zA-Z0-9_\-\./]+?\.(?:py|js|ts|json|html|css|md|txt|yaml|yml|sh|bat))\b",
        re.IGNORECASE,
    )

    def _replace_file_match(m: re.Match) -> str:
        token = m.group(1)
        token_lower = token.lower()

        # 1. Exact match to relative path
        if token_lower in rel_map:
            return rel_map[token_lower]

        # 2. Exact match to basename
        base_lower = os.path.basename(token_lower)
        if base_lower in base_map:
            matches = base_map[base_lower]
            if len(matches) == 1:
                return matches[0] if "/" in token else os.path.basename(matches[0])

        # 3. Fuzzy match across all project relative paths
        close_rels = difflib.get_close_matches(token_lower, list(rel_map.keys()), n=2, cutoff=0.85)
        if len(close_rels) == 1:
            return rel_map[close_rels[0]]
        elif len(close_rels) == 2:
            s0 = difflib.SequenceMatcher(None, token_lower, close_rels[0]).ratio()
            s1 = difflib.SequenceMatcher(None, token_lower, close_rels[1]).ratio()
            if s0 >= s1 + 0.10:
                return rel_map[close_rels[0]]

        # 4. Fuzzy match across all basenames
        close_bases = difflib.get_close_matches(base_lower, list(base_map.keys()), n=2, cutoff=0.85)
        if len(close_bases) == 1:
            matched_base = close_bases[0]
            if len(base_map[matched_base]) == 1:
                return base_map[matched_base][0] if "/" in token else os.path.basename(base_map[matched_base][0])

        return token

    t = file_pat.sub(_replace_file_match, t)
    return t


def is_low_confidence_utterance(text: str, confidence: Optional[float] = None) -> bool:
    """
    Returns True if the transcribed utterance is too short, unintelligible,
    or below minimum confidence threshold to execute reliably.
    """
    if not text or not text.strip():
        return True

    clean = text.strip()

    # Extremely short noise artifacts (e.g. "you", "um", "ah", ".")
    noise_artifacts = {"you", "um", "uh", "ah", "er", "oh", "hm", "hmm"}
    words = clean.lower().split()
    if clean.lower() in noise_artifacts or (words and all(w in noise_artifacts for w in words)):
        return True

    if confidence is not None and confidence < 0.25:
        return True

    return False


# ── Server-Side Continuation & Incomplete Utterance Detection ────────

TERMINAL_CONNECTORS = {
    "and", "or", "without", "then", "with", "but", "because", "so", "plus",
    "also", "if", "when", "that", "to", "for", "while", "which", "as",
    "than", "until", "unless", "since", "although", "though", "after",
    "before", "where", "at", "named", "called", "message", "name", "time",
}

TRAILING_PHRASES = [
    "instead of", "as well as", "such as", "due to", "in order to",
    "and then", "or else", "as long as",
    "and if they fail", "and if it fails", "and if they pass", "if they fail", "if it fails",
    "with message", "with the message", "with commit message",
]

COMPLETE_SHORT_PHRASES = {
    "cancel that", "do that", "stop that", "close that", "open that", "run that",
    "fix that", "try that", "drop that", "delete that", "kill that", "what is that",
}


def looks_incomplete(transcript: str, *, truncated: bool = False) -> bool:
    """
    Returns True if an utterance was truncated by the 35s hard cap, ends with
    conjunctions/connectors, trailing phrases, trailing commas, or open quotes.
    """
    if truncated:
        return True
    if not transcript or not isinstance(transcript, str):
        return False
    t = transcript.strip()
    if not t:
        return False

    # Trailing ellipsis, comma, or dash indicates pause/interruption or dangling thought
    if t.endswith(("...", "…", ",", "-", "–", "—")):
        return True

    # Unclosed quotes (odd number of quotes)
    if (t.count('"') % 2 != 0) or (t.count("'") % 2 != 0 and not re.search(r"\b[a-zA-Z]+'[a-zA-Z]+\b", t)):
        return True

    clean_t = re.sub(r"[^\w\s]", "", t).strip().lower()
    if not clean_t:
        return False

    if clean_t in COMPLETE_SHORT_PHRASES:
        return False

    for phrase in TRAILING_PHRASES:
        if clean_t.endswith(phrase):
            return True

    words = clean_t.split()
    if words:
        last = words[-1]
        if last in TERMINAL_CONNECTORS:
            if last == "that" and clean_t in COMPLETE_SHORT_PHRASES:
                return False
            if last == "time" and (clean_t.endswith("daylight saving time") or t.endswith("?")):
                return False
            if last == "message" and clean_t.endswith(("appropriate message", "commit message", "good message", "custom message")):
                return False
            if last == "name" and t.endswith("?"):
                return False
            return True

    return False


def merge_continuation(previous: str, new_chunk: str) -> str:
    """
    Merges two consecutive speech clips, removing duplicated overlapping words
    at the boundary (e.g. "run the tests and" + "and check git" -> "run the tests and check git").
    """
    if not previous:
        return new_chunk or ""
    if not new_chunk:
        return previous or ""

    prev_clean = previous.strip().rstrip(",;:-")
    new_clean = new_chunk.strip().lstrip(",;:-")

    prev_words = prev_clean.split()
    new_words = new_clean.split()

    if not prev_words:
        return new_clean
    if not new_words:
        return prev_clean

    max_k = min(len(prev_words), len(new_words), 5)
    overlap_count = 0
    for k in range(max_k, 0, -1):
        prev_tail = [w.lower().strip(".,!?:;\"'") for w in prev_words[-k:]]
        new_head = [w.lower().strip(".,!?:;\"'") for w in new_words[:k]]
        if prev_tail == new_head:
            overlap_count = k
            break

    if overlap_count > 0:
        merged_words = prev_words + new_words[overlap_count:]
        return " ".join(merged_words)

    return f"{prev_clean} {new_clean}"


# ── Whisper Silence Hallucination Detection ──────────────────────────

WHISPER_HALLUCINATION_PATTERNS = [
    re.compile(r"^(?:thanks\s+for\s+watching|thank\s+you\s+for\s+watching)[\.\!\?]*$", re.IGNORECASE),
    re.compile(r"^(?:subtitles?\s*by|community\s*subtitles|translated\s*by)[\.\!\?\s]*$", re.IGNORECASE),
    re.compile(r"^(?:amara\.org|mbc)[\.\!\?]*$", re.IGNORECASE),
    re.compile(r"^[\s\.\,\!\?\-\_]*$"),
]


def is_whisper_hallucination(transcript: str, *, no_speech_prob: Optional[float] = None) -> bool:
    """
    Returns True for common Whisper silence artifacts or when no_speech_prob > 0.6.
    """
    if no_speech_prob is not None and no_speech_prob > 0.6:
        return True
    if not transcript or not isinstance(transcript, str):
        return True
    t = transcript.strip()
    if not t:
        return True
    for pat in WHISPER_HALLUCINATION_PATTERNS:
        if pat.match(t):
            return True
    return False


# ── Execution Confirmation Gate & Affirmative/Negative Checks ────────

AFFIRMATIVE_TERMS = {
    "yes", "yeah", "yep", "do it", "go ahead", "proceed", "sure", "yup",
    "please", "affirmative", "confirm", "ok", "okay", "yes please", "do that",
}

NEGATIVE_TERMS = {
    "no", "cancel", "don't", "stop", "never mind", "nevermind", "abort",
    "nope", "negative", "don't do that", "no thanks", "no stop",
}

_DESTRUCTIVE_PATTERNS = re.compile(
    r"\b(delete|remove|rm\b|erase|kill|terminate|shutdown|drop\s+database|drop\s+table|wipe|format|reset\s+--hard)\b",
    re.IGNORECASE,
)


def is_affirmative(text: str) -> bool:
    clean = re.sub(r"[^\w\s]", "", text.lower()).strip()
    return clean in AFFIRMATIVE_TERMS or clean.startswith(("yes ", "yeah ", "sure "))


def is_negative(text: str) -> bool:
    clean = re.sub(r"[^\w\s]", "", text.lower()).strip()
    return clean in NEGATIVE_TERMS or clean.startswith(("no ", "don't ", "dont ", "stop ", "cancel", "never mind", "nevermind", "abort"))


def is_potentially_destructive(text: str, intent_name: str) -> bool:
    if intent_name in ("GENERAL_CHAT", "QUESTION_ANSWER", "GREETING", "STATUS"):
        return False
    return bool(_DESTRUCTIVE_PATTERNS.search(text))


@dataclass
class PendingGateAction:
    session_id: str
    original_text: str
    intent: Any
    created_at: float
    expires_at: float
    metadata: Dict[str, Any] = field(default_factory=dict)


class VoiceConfirmationGate:
    def __init__(self, ttl_seconds: float = 20.0):
        self.ttl_seconds = ttl_seconds
        self._gates: Dict[str, PendingGateAction] = {}

    def get_pending(self, session_id: str) -> Optional[PendingGateAction]:
        now = time.time()
        gate = self._gates.get(session_id)
        if not gate:
            return None
        if now > gate.expires_at:
            del self._gates[session_id]
            return None
        return gate

    def register(
        self,
        session_id: str,
        original_text: str,
        intent: Any,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PendingGateAction:
        now = time.time()
        gate = PendingGateAction(
            session_id=session_id,
            original_text=original_text,
            intent=intent,
            created_at=now,
            expires_at=now + self.ttl_seconds,
            metadata=metadata or {},
        )
        self._gates[session_id] = gate
        return gate

    def pop(self, session_id: str) -> Optional[PendingGateAction]:
        now = time.time()
        gate = self._gates.pop(session_id, None)
        if not gate:
            return None
        if now > gate.expires_at:
            return None
        return gate

    def clear(self, session_id: str) -> None:
        self._gates.pop(session_id, None)


@dataclass
class PendingContinuation:
    session_id: str
    text: str
    timer_task: Optional[asyncio.Task]
    clips_count: int
    created_at: float


class VoiceContinuationBuffer:
    def __init__(self, window_seconds: float = 4.0):
        self.window_seconds = window_seconds
        self._pending: Dict[str, PendingContinuation] = {}

    def get_pending(self, session_id: str) -> Optional[PendingContinuation]:
        return self._pending.get(session_id)

    def cancel_timer(self, session_id: str) -> None:
        pending = self._pending.get(session_id)
        if pending and pending.timer_task and not pending.timer_task.done():
            pending.timer_task.cancel()

    def store(
        self,
        session_id: str,
        text: str,
        timer_task: Optional[asyncio.Task] = None,
        clips_count: int = 1,
    ) -> PendingContinuation:
        self.cancel_timer(session_id)
        cont = PendingContinuation(
            session_id=session_id,
            text=text,
            timer_task=timer_task,
            clips_count=clips_count,
            created_at=time.time(),
        )
        self._pending[session_id] = cont
        return cont

    def pop(self, session_id: str) -> Optional[PendingContinuation]:
        self.cancel_timer(session_id)
        return self._pending.pop(session_id, None)

    def clear(self, session_id: str) -> None:
        self.cancel_timer(session_id)
        self._pending.pop(session_id, None)


_confirmation_gate = VoiceConfirmationGate()
_continuation_buffer = VoiceContinuationBuffer()


def get_confirmation_gate() -> VoiceConfirmationGate:
    return _confirmation_gate


def get_continuation_buffer() -> VoiceContinuationBuffer:
    return _continuation_buffer



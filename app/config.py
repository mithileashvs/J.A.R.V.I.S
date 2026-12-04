import os
from dotenv import load_dotenv

# Deterministically load .env from the project root on initial import.
# Using a guard prevents reloading in tests from clobbering monkeypatched env vars.
def _find_project_root() -> str:
    cur = os.path.dirname(os.path.abspath(__file__))
    while cur and cur != os.path.dirname(cur):
        if os.path.isfile(os.path.join(cur, "startup.bat")) or os.path.isfile(os.path.join(cur, ".env")):
            return cur
        cur = os.path.dirname(cur)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_project_root = _find_project_root()
_env_path = os.path.join(_project_root, ".env")
if os.path.isfile(_env_path) and not os.getenv("_JARVIS_DOTENV_LOADED"):
    load_dotenv(_env_path)
    os.environ["_JARVIS_DOTENV_LOADED"] = "1"


# ── Google Gemini Cloud Fallback (Optional, Offline-Safe) ───────
# Local Ollama is 100% default. Gemini is disabled by default and only
# used when GEMINI_ENABLED is explicitly true and GEMINI_API_KEY is set.
GEMINI_ENABLED          = os.getenv("GEMINI_ENABLED", "false").lower() in ("true", "1", "yes")
GEMINI_API_KEY          = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
GEMINI_FALLBACK_ENABLED = os.getenv("GEMINI_FALLBACK_ENABLED", "false").lower() in ("true", "1", "yes")

# S13 Cloud-Use Control: Setting listing which features send data off laptop
CLOUD_USE_ENABLED = os.getenv("JARVIS_CLOUD_USE_ENABLED", "false").lower() in ("true", "1", "yes")

OFF_LAPTOP_FEATURES = {
    "groq_stt": {
        "name": "Groq Speech-to-Text",
        "description": "Transcribes user speech via Groq cloud API",
        "enabled": os.getenv("GROQ_STT_ENABLED", "false").lower() in ("true", "1", "yes") and bool(os.getenv("GROQ_API_KEY")),
        "destinations": ["api.groq.com"],
    },
    "gemini_llm_fallback": {
        "name": "Gemini LLM Fallback",
        "description": "Fallback text generation when local Ollama models fail",
        "enabled": GEMINI_ENABLED and GEMINI_FALLBACK_ENABLED and bool(GEMINI_API_KEY),
        "destinations": ["generativelanguage.googleapis.com"],
    },
    "gemini_tts": {
        "name": "Gemini TTS",
        "description": "Cloud voice synthesis fallback when local Piper TTS fails",
        "enabled": os.getenv("GEMINI_TTS_ENABLED", "false").lower() in ("true", "1", "yes") and bool(GEMINI_API_KEY),
        "destinations": ["generativelanguage.googleapis.com"],
    },
}

# ── Gmail ──────────────────────────────────────────────────
GMAIL_USER         = os.getenv("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")

# ── JARVIS Server ──────────────────────────────────────────
FRONTEND_PORT = int(os.getenv("JARVIS_FRONTEND_PORT", "3000"))
BACKEND_PORT  = int(os.getenv("JARVIS_BACKEND_PORT", "8000"))

# ── Memory Configuration (Phase 4) ─────────────────────────
MAX_MEMORY_TOKENS = int(os.getenv("MAX_MEMORY_TOKENS", "300"))

# ── LAN Mode & Security (Phase 1A) ─────────────────────────
# Opt-in LAN access: default is False for maximum security (localhost only).
ENABLE_LAN = os.getenv("JARVIS_ENABLE_LAN", "false").lower() in ("true", "1", "yes")

# When LAN mode is enabled, the backend binds to 0.0.0.0; otherwise it binds
# strictly to 127.0.0.1.
BACKEND_HOST = "0.0.0.0" if ENABLE_LAN else "127.0.0.1"

# Production Transport & Reverse-Proxy Configuration (Batch 8.2 / Task G)
ENABLE_TLS              = os.getenv("JARVIS_ENABLE_TLS", "false").lower() in ("true", "1", "yes")
TLS_CERT_FILE           = os.getenv("JARVIS_TLS_CERTFILE", "").strip()
TLS_KEY_FILE            = os.getenv("JARVIS_TLS_KEYFILE", "").strip()
BEHIND_REVERSE_PROXY    = os.getenv("JARVIS_BEHIND_REVERSE_PROXY", "false").lower() in ("true", "1", "yes")
REQUIRE_TLS_FOR_REMOTE  = os.getenv("JARVIS_REQUIRE_TLS_FOR_REMOTE", "false").lower() in ("true", "1", "yes")

# API Token for LAN mode / authenticated endpoints.
# Never hardcoded; read from environment or .env file.
API_KEY = (os.getenv("JARVIS_API_KEY") or os.getenv("JARVIS_API_TOKEN") or "").strip()

# Allowed CORS Origins: explicitly enumerated (wildcard '*' is forbidden).
DEFAULT_ALLOWED_ORIGINS = [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5500",
    "http://127.0.0.1:5500",
    # Android Emulator Loopback Host (Section 4 & DEF-011)
    "http://10.0.2.2:8000",
    "http://10.0.2.2:3000",
    "http://10.0.2.2:5500",
]
_env_origins = os.getenv("JARVIS_ALLOWED_ORIGINS", "")
if _env_origins:
    ALLOWED_ORIGINS = [o.strip() for o in _env_origins.split(",") if o.strip()]
else:
    ALLOWED_ORIGINS = list(DEFAULT_ALLOWED_ORIGINS)

# ── SQLite Memory ──────────────────────────────────────────
DB_PATH = os.getenv("JARVIS_DB_PATH", "jarvis_memory.db")

# ── Ollama Models & Configuration ──────────────────────────
# J.A.R.V.I.S. 2.0: Single unified default model (qwen3.5:4b) for all AI
# tasks (general chat, coding, planning, tool selection, vision) to ensure
# ultra-low latency, zero VRAM thrashing on 6GB VRAM, and full multimodal capability.
DEFAULT_MODEL    = "qwen3.5:4b"
TEXT_MODEL       = os.getenv("JARVIS_TEXT_MODEL", os.getenv("OLLAMA_MODEL", DEFAULT_MODEL))
VISION_MODEL     = os.getenv("JARVIS_VISION_MODEL", TEXT_MODEL)
CODING_MODEL     = os.getenv("JARVIS_CODING_MODEL", TEXT_MODEL)
OLLAMA_BASE_URL  = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_THINK     = os.getenv("OLLAMA_THINK", "false").lower() in ("true", "1", "yes")

# Hardware constraint: RTX 4050 6GB VRAM.
# Disallow heavy 8B model fallback by default to prevent VRAM paging stalls.
ALLOW_HEAVY_FALLBACK = os.getenv("ALLOW_HEAVY_FALLBACK", "false").lower() in ("true", "1", "yes")

# ── Validation ─────────────────────────────────────────────
# NOTE: JARVIS runs 100% locally now (Ollama + faster-whisper + Piper).
# GOOGLE_API_KEY/GEMINI_MODEL are leftovers from an earlier Gemini-backed
# version and are no longer imported or called by any code in this
# project (main.py's ask_ollama() and agent.py's LLM both talk to Ollama
# only). Previously validate() treated GOOGLE_API_KEY as required and
# raised EnvironmentError — an unhandled exception at *import time* of
# config.py — the moment it was empty. Since main.py does
# `from config import ...` before anything else, that exception would
# abort the entire backend before uvicorn ever starts, which looks
# exactly like "JARVIS does not respond" (nothing is listening on
# :8000, so the frontend's /chat calls just fail).
# GOOGLE_API_KEY is no longer enforced.
def get_tls_config() -> dict:
    """
    Resolve and strictly validate native TLS configuration at runtime.
    Fails closed if partial, unreadable, or missing cert/key files are configured,
    or if remote LAN exposure is required to enforce TLS without native TLS or a proxy.
    Never silently falls back to plain HTTP when TLS was requested.
    """
    enable_tls = os.getenv("JARVIS_ENABLE_TLS", "true" if ENABLE_TLS else "false").lower() in ("true", "1", "yes")
    cert_file = os.getenv("JARVIS_TLS_CERTFILE", TLS_CERT_FILE).strip()
    key_file = os.getenv("JARVIS_TLS_KEYFILE", TLS_KEY_FILE).strip()
    behind_proxy = os.getenv("JARVIS_BEHIND_REVERSE_PROXY", "true" if BEHIND_REVERSE_PROXY else "false").lower() in ("true", "1", "yes")
    require_remote_tls = os.getenv("JARVIS_REQUIRE_TLS_FOR_REMOTE", "true" if REQUIRE_TLS_FOR_REMOTE else "false").lower() in ("true", "1", "yes")
    enable_lan = os.getenv("JARVIS_ENABLE_LAN", "true" if ENABLE_LAN else "false").lower() in ("true", "1", "yes")

    has_cert = bool(cert_file)
    has_key = bool(key_file)
    if has_cert != has_key:
        raise ValueError("TLS configuration incomplete: both JARVIS_TLS_CERTFILE and JARVIS_TLS_KEYFILE must be specified together.")

    tls_active = enable_tls or (has_cert and has_key)
    if tls_active:
        if not has_cert or not has_key:
            raise ValueError("JARVIS_ENABLE_TLS is enabled but JARVIS_TLS_CERTFILE / JARVIS_TLS_KEYFILE are unset.")
        if not os.path.isfile(cert_file):
            raise ValueError(f"Configured JARVIS_TLS_CERTFILE does not exist: {cert_file}")
        if not os.path.isfile(key_file):
            raise ValueError(f"Configured JARVIS_TLS_KEYFILE does not exist: {key_file}")

    if require_remote_tls and enable_lan and not tls_active and not behind_proxy:
        raise ValueError(
            "JARVIS_REQUIRE_TLS_FOR_REMOTE is true with JARVIS_ENABLE_LAN=true, but neither valid native TLS "
            "(JARVIS_TLS_CERTFILE + JARVIS_TLS_KEYFILE) nor JARVIS_BEHIND_REVERSE_PROXY=true is configured."
        )

    return {
        "enabled": tls_active,
        "certfile": cert_file if tls_active else None,
        "keyfile": key_file if tls_active else None,
        "behind_reverse_proxy": behind_proxy,
    }


def validate():
    # LAN mode security validation: Fail-closed if LAN access is enabled
    # without a valid, sufficiently long API key.
    if ENABLE_LAN:
        if not API_KEY or len(API_KEY) < 16:
            raise ValueError(
                "Security validation failed: JARVIS_ENABLE_LAN is true but JARVIS_API_KEY "
                "is not set or is shorter than 16 characters. LAN access requires a strong, "
                "secure API token. Set JARVIS_API_KEY in your environment or .env file."
            )
    get_tls_config()


validate()
import sys
sys.modules['config'] = sys.modules[__name__]
sys.modules['app.config'] = sys.modules[__name__]

# STT device selection: auto | cuda | cpu
STT_DEVICE = os.getenv("STT_DEVICE", "auto").lower()

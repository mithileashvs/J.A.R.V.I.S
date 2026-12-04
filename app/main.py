import os
import sys
import subprocess
import time
import base64
import asyncio
import tempfile
import uuid
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Optional

import logging
from fastapi import FastAPI, File, Form, UploadFile, Request, HTTPException
import fastapi.routing
if hasattr(fastapi.routing, "_IncludedRouter") and not hasattr(fastapi.routing._IncludedRouter, "path"):
    fastapi.routing._IncludedRouter.path = property(lambda self: getattr(self.include_context, "prefix", "") or "")
from fastapi.responses import JSONResponse, Response, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import ollama  # noqa: F401 - re-exported for tests
if hasattr(ollama, "_client") and hasattr(ollama._client, "_client"):
    import httpx
    ollama._client._client.timeout = httpx.Timeout(timeout=60.0, connect=5.0)
import hmac
import hashlib

logger = logging.getLogger("jarvis-main")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app.config as config
from app.config import (
    ALLOWED_ORIGINS,
    API_KEY,
    TEXT_MODEL,
    VISION_MODEL,
)
from memory import (
    init_db,
    save_message,
    get_history,
    get_stats,
    log_event,
    get_recent_events,
    clear_events,
)
from state import state_manager, JarvisState
from intent_router import classify as classify_intent
import model_selector
from context_manager import context_manager
try:
    from app.automation.suggestion_engine import suggestion_engine
except ImportError:
    from suggestion_engine import suggestion_engine
import code_analysis
import document_intelligence
import reminders
import proactive_engine
import context_engine

_WINDOWS = sys.platform.startswith("win")
_SERVER_START_TIME = time.time()
_BUILD_INFO = None


def get_build_info() -> dict:
    global _BUILD_INFO
    if _BUILD_INFO is None:
        git_commit = "unknown"
        git_branch = "unknown"
        from app.tools.terminal_tools import get_sanitized_subprocess_env
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                env=get_sanitized_subprocess_env(),
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                git_commit = res.stdout.strip()
        except Exception:
            pass

        try:
            res = subprocess.run(
                ["git", "branch", "--show-current"],
                env=get_sanitized_subprocess_env(),
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                git_branch = res.stdout.strip()
        except Exception:
            pass

        start_iso = datetime.fromtimestamp(_SERVER_START_TIME, tz=timezone.utc).isoformat()
        _BUILD_INFO = {
            "git_commit": git_commit,
            "branch": git_branch,
            "start_time": start_iso,
        }
    return _BUILD_INFO

# ── Phase 5: intelligence layer, CSE/study/hackathon assistants ───
from assistants import study_assistant

# ── Phase 6: workflow engine + concrete workflow kinds ─────────────
# Importing `workflows` registers every WorkflowKindSpec (project_review,
# ...) onto the shared workflow_engine singleton — same pattern as
# tool_registry.py building its default tool registry at import time.
import workflows  # noqa: F401 — registers workflow kinds as a side effect
from project_health import project_health_monitor

# ── Ollama Setup ───────────────────────────────────────────
# Section 8: no more hardcoded model name — TEXT_MODEL/VISION_MODEL
# come from config.py (JARVIS_TEXT_MODEL / JARVIS_VISION_MODEL env
# vars). OLLAMA_MODEL is kept as an alias so the handful of other
# modules/tests that still reference main.OLLAMA_MODEL keep working.
OLLAMA_MODEL = TEXT_MODEL


# ── Pipeline & Agent Imports ──────────────────────────────
from app.core.network_security import (
    _is_loopback_connection,
    _is_request_authenticated,
    _is_origin_allowed,
    _is_host_allowed,
    extract_proxy_context,
    resolve_request_principal,
    authorize_session_request,
)
from app.voice.agent_process import (
    agent_process,
    agent_status,
    voice_status,
    voice_is_ready,
    start_agent,
    stop_agent,
)
from app.pipeline import (
    run_turn,
    ChatRequest,
    ChatResponse,
    ask_ollama,
    ask_ollama_vision,
    _remember_attachment,
    _recall_attachment,
    _attachment_replacement_note,
    _mentions_any,
)

# ── WebSocket Connection Manager ───────────────────────────
from app.ws.manager import manager


_WARMUP_TASK: Optional[asyncio.Task] = None
_MODEL_CHECK_TASK: Optional[asyncio.Task] = None


# ── Bounded Non-Blocking Startup Warm-up ───────────────────
async def _warm_ollama() -> None:
    """Ping Ollama with identical runner/sampling options to normal chat defaults."""
    try:
        from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE
        from app.ai.llm_orchestrator import _chat_call
        # Cold loading qwen3.5:4b on 16GB RAM + RTX 4050 measured ~6.75s; allow 15s read budget
        # without delaying FastAPI readiness (runs in background create_task).
        warmup_client = get_ollama_client(15.0)
        await asyncio.wait_for(
            asyncio.to_thread(
                _chat_call,
                warmup_client,
                model=OLLAMA_MODEL,
                messages=[{"role": "user", "content": "ping"}],
                options=get_ollama_options("warm_up"),
                keep_alive=DEFAULT_KEEP_ALIVE,
                think=False,
            ),
            timeout=15.0,
        )
        print(f"[JARVIS] Ollama verified — model {OLLAMA_MODEL} ready.")
        log_event("ollama_ready", f"Ollama model {OLLAMA_MODEL} loaded and ready")
    except asyncio.CancelledError:
        logger.debug("[STARTUP] Ollama warm-up task cancelled during shutdown.")
        raise
    except Exception as e:
        err_msg = str(e).strip() or "timed out after 15.0s"
        print(f"[JARVIS] WARNING: Ollama warm-up skipped or timed out: {err_msg}")
        log_event("error", f"Ollama not available or warm-up timed out: {err_msg}")


async def _check_models_bg() -> None:
    """Run lightweight ollama.list() model inventory check off the startup critical path."""
    try:
        availability = await asyncio.to_thread(model_selector.check_model_availability)
        for label, info in availability["models"].items():
            if info["name"] and not info["available"]:
                print(f"[JARVIS] WARNING: configured {label} model '{info['name']}' does not appear to be pulled in Ollama.")
            elif info["name"]:
                print(f"[JARVIS] Model check: {label} = {info['name']} (available)")
    except asyncio.CancelledError:
        logger.debug("[STARTUP] Model inventory background task cancelled during shutdown.")
        raise
    except Exception as e:
        logger.debug(f"[MODEL] Background availability check notice: {e}")


def get_startup_background_tasks() -> dict[str, bool]:
    """Return active state of tracked background startup workers for verification/accounting."""
    return {
        "warmup_active": bool(_WARMUP_TASK is not None and not _WARMUP_TASK.done()),
        "model_check_active": bool(_MODEL_CHECK_TASK is not None and not _MODEL_CHECK_TASK.done()),
    }


# ── Lifespan ───────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[JARVIS] Initialising database...")
    init_db()
    # Bug fix (found via live end-to-end testing, not caught by the
    # test suite): project_memory.py's tables were never created on
    # server startup — only memory.py's init_db() was called here.
    # Every test that touched project memory called
    # init_project_memory_db() explicitly in its own fixture, which
    # masked this in CI/pytest; a genuinely fresh production database
    # would 500 on the very first inspect_project/save_project_memory/
    # debug_investigation call with "no such table: projects".
    import project_memory
    project_memory.init_project_memory_db()
    # Phase 5: study_topics table, same CREATE TABLE IF NOT EXISTS
    # pattern as memory.init_db()/project_memory.init_project_memory_db()
    # above — a fresh DB needs this exactly like it needed the project
    # memory fix documented above (see Phase 3 summary), so it goes
    # through the same real startup path rather than being lazily
    # created on first use.
    study_assistant.init_study_db()
    reminders.init_reminders_db()
    from app.core import device_trust as _dt_startup
    _dt_startup.init_device_trust_tables()
    _dt_startup.recover_stale_idempotency_records()
    log_event("system_start", "JARVIS backend starting up")

    # Phase 4 Feature 3: background task notifications (failure/success)
    # need to reach the same WS clients everything else broadcasts to.
    # Wired here rather than passed per-call because tool_registry's
    # handlers only ever receive **args — see background_tasks.py's
    # TaskManager.set_broadcast_fn docstring.
    import background_tasks
    background_tasks.task_manager.set_broadcast_fn(manager.broadcast)

    # Phase 6 Feature 6 (remaining work) — automatic/periodic health
    # monitoring. Wiring the broadcast fn here does not itself start
    # the checker loop (it stays opt-in via the "start automatic health
    # monitoring" chat command) — this only makes sure that whenever it
    # IS started, its alerts can reach WS clients, same as
    # background_tasks above.
    project_health_monitor.set_broadcast_fn(manager.broadcast)

    # PROACTIVE INTELLIGENCE — CPU/RAM/GPU/temp/battery/network,
    # security, storage, and voice-availability monitoring with real
    # debouncing/cooldown/severity/recovery (see proactive_engine.py).
    # Safe to auto-start unconditionally: it's not project-scoped
    # opt-in like project_health_monitor, every detector is a cheap
    # local psutil/PowerShell read (never a new security scan, never
    # the LLM), and it can be turned off at runtime via
    # POST /proactive/toggle (Section 19) without restarting.
    proactive_engine.proactive_engine.set_broadcast_fn(manager.broadcast)
    proactive_engine.proactive_engine.start()

    # Non-blocking bounded single-flight warm-up & model-routing availability check:
    # Neither blocks FastAPI server readiness (~2s saved when Ollama is cold/offline),
    # and both task handles are tracked and cancelled cleanly on shutdown.
    global _WARMUP_TASK, _MODEL_CHECK_TASK
    if _WARMUP_TASK is None or _WARMUP_TASK.done():
        _WARMUP_TASK = asyncio.create_task(_warm_ollama())
    if _MODEL_CHECK_TASK is None or _MODEL_CHECK_TASK.done():
        _MODEL_CHECK_TASK = asyncio.create_task(_check_models_bg())

    # Start the fully local voice pipeline (faster-whisper + piper)
    print("[JARVIS] Initializing local voice pipeline (faster-whisper + piper)...")
    start_agent()

    # Track application process ownership via runtime PID file (JAR-006)
    from app.core.process_guard import write_pid_file, remove_pid_file
    write_pid_file(port=getattr(config, "BACKEND_PORT", 8000), host=getattr(config, "BACKEND_HOST", "127.0.0.1"))

    try:
        yield
    finally:
        print("[JARVIS] Shutting down...")
        for task_ref_name in ("_WARMUP_TASK", "_MODEL_CHECK_TASK"):
            bg_task = globals().get(task_ref_name)
            if bg_task is not None and not bg_task.done():
                bg_task.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(bg_task), timeout=1.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
            globals()[task_ref_name] = None
        remove_pid_file(only_if_pid=os.getpid())
        stop_agent()
        # Kill any still-running background tasks (Phase 4 Feature 3) so a
        # monitored `npm run dev` doesn't outlive this backend process as
        # an orphan subprocess.
        background_tasks.task_manager.shutdown_all()
        # Graceful shutdown of the health-monitor loop (Feature 6
        # requirement) — no-op if it was never started.
        project_health_monitor.stop_auto_monitor()
        proactive_engine.proactive_engine.stop()
        log_event("system_stop", "JARVIS backend shutting down")


# ── FastAPI App ────────────────────────────────────────────
app = FastAPI(
    title="JARVIS Backend",
    description="J.A.R.V.I.S Personal AI Assistant API — 100% Local",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    from app.tools.action_lifecycle import redact_sensitive_data
    safe_detail = redact_sensitive_data(exc.detail) if isinstance(exc.detail, (str, dict, list)) else exc.detail
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": safe_detail},
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    from app.tools.action_lifecycle import redact_sensitive_data
    err_msg = redact_sensitive_data(str(exc))
    logging.getLogger("jarvis-main").error(f"Unhandled server error on {request.method} {request.url.path}: {err_msg}")
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred.", "error": err_msg[:200]},
    )

from app.api.notes import router as notes_router
from app.api.reminders import router as reminders_router
from app.api.tasks import router as tasks_router
from app.api.notifications import router as notifications_router
from app.api.sessions import router as sessions_router
from app.api.workstation import router as workstation_router
from app.api.projects import router as projects_router
from app.api.tools import router as tools_router
from app.api.memory import router as memory_router
from app.api.voice_rest import router as voice_rest_router
from app.api.sync import router as sync_router
from app.api.devices import router as devices_router
from app.ws.conversation import router as conversation_router

app.include_router(notes_router)
app.include_router(reminders_router)
app.include_router(tasks_router)
app.include_router(notifications_router)
app.include_router(sessions_router)
app.include_router(workstation_router)
app.include_router(projects_router)
app.include_router(tools_router)
app.include_router(memory_router)
app.include_router(voice_rest_router)
app.include_router(sync_router)
app.include_router(devices_router)
app.include_router(conversation_router)

_PUBLIC_PATHS = {
    "/",
    "/api",
    "/status",
    "/health",
    "/favicon.ico",
    "/api/version",
    "/api/auth/challenge",
    "/api/auth/token",
    "/api/settings/cloud",
    "/api/devices/pair/complete",
    "/devices/pair/complete",
}

_PUBLIC_EXTENSIONS = (
    ".html", ".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".ico", ".woff", ".woff2", ".ttf"
)


@app.middleware("http")
async def security_and_auth_middleware(request: Request, call_next):
    # Allow CORS preflight requests
    if request.method == "OPTIONS":
        return await call_next(request)

    # Origin validation for CORS (checked on all cross-origin requests)
    origin = request.headers.get("origin")
    host_header = request.headers.get("host")
    if origin and not _is_origin_allowed(origin, host_header):
        return JSONResponse(
            status_code=403,
            content={"detail": "Forbidden: Origin not allowed"}
        )

    # Host header validation (S1: DNS rebinding and host poisoning protection)
    strict_auth = os.getenv("JARVIS_STRICT_AUTH", "enforce").lower()
    is_strict = strict_auth in ("enforce", "true", "1", "yes")

    if not _is_host_allowed(host_header):
        if is_strict:
            logger.warning(f"Forbidden: Untrusted Host header '{host_header}' blocked in enforce mode")
            return JSONResponse(
                status_code=400,
                content={"detail": f"Bad Request: Host header '{host_header}' is not allowed"}
            )
        else:
            logger.warning(f"Untrusted Host header received in log-only mode: {host_header}")

    # Disallow credentials in URL query parameters (prevents URL logging leaks)
    query_keys = set(request.query_params.keys())
    if any(k in query_keys for k in ("token", "api_key", "key", "secret")):
        return JSONResponse(
            status_code=400,
            content={"detail": "Credentials in URL query parameters are forbidden. Use Authorization: Bearer header."}
        )

    path = request.url.path

    # Public health, status, and API routes
    if path in _PUBLIC_PATHS:
        return await call_next(request)

    # Voice readiness probe: GET is public (used by startup scripts); POST is protected
    if path == "/voice/ready" and request.method == "GET":
        return await call_next(request)

    # Public static files from frontend: strictly GET and HEAD, verifying disk path within frontend/
    if request.method in ("GET", "HEAD"):
        is_static_extension = any(path.endswith(ext) for ext in _PUBLIC_EXTENSIONS)
        is_asset = path.startswith("/assets/")
        if is_static_extension or is_asset:
            # Suffix auth bypass protection: do not bypass auth for API endpoints with static extensions
            if not path.startswith(("/api/", "/voice/", "/tasks/", "/notes/", "/system/")):
                frontend_dir = os.path.abspath("frontend")
                requested_rel = path.lstrip("/")
                target_file = os.path.abspath(os.path.join(frontend_dir, requested_rel))
                try:
                    if os.path.commonpath([frontend_dir, target_file]) == frontend_dir and (os.path.isfile(target_file) or path in ("", "/")):
                        return await call_next(request)
                except ValueError:
                    pass
                    return await call_next(request)

    # Authentication validation on protected endpoints
    auth_info = resolve_request_principal(request)
    if not auth_info["authenticated"]:
        err_code = "device_revoked" if auth_info.get("auth_method") == "revoked" else "unauthorized"
        err_detail = (
            "Unauthorized: device credential revoked"
            if err_code == "device_revoked"
            else "Unauthorized: valid Bearer token required"
        )
        return JSONResponse(
            status_code=401,
            content={"error": err_code, "detail": err_detail},
            headers={"WWW-Authenticate": "Bearer"},
        )

    return await call_next(request)


# ── Pydantic Models ────────────────────────────────────────
# ── REST Endpoints ─────────────────────────────────────────
@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    fav_path = os.path.join("frontend", "favicon.ico")
    if os.path.isfile(fav_path):
        return FileResponse(fav_path)
    return Response(status_code=204)


@app.get("/api/version")
async def get_version():
    info = get_build_info()
    return {
        "status": "ok",
        "version": "2.1.0",
        "git_commit": info["git_commit"],
        "branch": info["branch"],
        "start_time": info["start_time"],
        "build": info,
    }


@app.get("/api")
async def root():
    # BUG FIX: this used to be registered at "/" (bare root), which
    # returned JSON — but nothing in this file ever served the actual
    # frontend/index.html, app.js, style.css at "/", so opening
    # http://localhost:8000 in a browser (what startup.bat's newer
    # single-port version does) showed raw JSON instead of the UI.
    # /status already returns this same info and more, so nothing
    # here duplicates lost functionality — this route just moved to
    # "/api" (matching startup.bat's own printed text: "API JSON:
    # http://localhost:8000/api") so "/" is free for the real UI,
    # served by the StaticFiles mount at the very end of this file.
    return {
        "status":  "online",
        "name":    "J.A.R.V.I.S",
        "version": "2.1.0",
        "engine":  f"ollama/{TEXT_MODEL}" + (f" + {VISION_MODEL} (vision)" if VISION_MODEL else ""),
        "message": "Online and ready. Fully local."
    }


class AuthChallengeRequest(BaseModel):
    nonce: str
    device_id: Optional[str] = None


@app.post("/api/auth/challenge")
async def auth_challenge(req: AuthChallengeRequest):
    """Server identity challenge endpoint.

    Allows clients to verify that the server possesses the configured API key
    or paired device challenge key via HMAC-SHA256 without transmitting Bearer tokens.
    """
    current_api_key = getattr(config, "API_KEY", "")
    device_proof = None
    if req.device_id:
        from app.core import device_trust
        c_key = device_trust.get_device_challenge_key(req.device_id)
        if c_key:
            device_proof = hmac.new(
                c_key.encode("utf-8"),
                req.nonce.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()

    if not current_api_key and not device_proof:
        return JSONResponse(
            status_code=503,
            content={"detail": "Server has no API key configured"}
        )
    proof = (
        hmac.new(
            current_api_key.encode("utf-8"),
            req.nonce.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if current_api_key
        else device_proof
    )
    resp: dict = {
        "server_id": "jarvis-backend",
        "proof": proof,
        "engine": f"ollama/{TEXT_MODEL}",
    }
    if device_proof:
        resp["device_proof"] = device_proof
    return resp


_BOOTSTRAP_RATE_LIMIT = 30  # max requests per window
_BOOTSTRAP_RATE_WINDOW = 60.0  # seconds window
_bootstrap_rate_tracker: dict[str, list[float]] = {}


def _check_bootstrap_rate_limit(client_ip: str) -> bool:
    """Return True if under rate limit, False if rate limited."""
    now = time.time()
    ip_key = client_ip or "loopback"
    history = _bootstrap_rate_tracker.setdefault(ip_key, [])
    cutoff = now - _BOOTSTRAP_RATE_WINDOW
    _bootstrap_rate_tracker[ip_key] = [t for t in history if t > cutoff]
    if len(_bootstrap_rate_tracker[ip_key]) >= _BOOTSTRAP_RATE_LIMIT:
        return False
    _bootstrap_rate_tracker[ip_key].append(now)
    return True


def _reset_bootstrap_rate_limits():
    """Reset rate limiter state (used in tests)."""
    _bootstrap_rate_tracker.clear()


@app.get("/api/auth/token")
async def get_bootstrap_token(request: Request):
    """Same-origin bootstrap token endpoint for the HUD browser client.
    Allows same-origin browser clients to retrieve the configured API token
    over loopback without compromising security or exposing endpoints to remote attackers.
    """
    client_host = getattr(request.client, "host", "") if request.client else ""
    proxy_ctx = extract_proxy_context(client_host, request.headers)
    if not proxy_ctx["is_direct_loopback"]:
        return JSONResponse(
            status_code=403,
            content={"detail": "Forbidden: Token bootstrap only permitted from genuine loopback"}
        )

    origin = request.headers.get("origin")
    host_header = request.headers.get("host")
    if origin and not _is_origin_allowed(origin, host_header):
        return JSONResponse(status_code=403, content={"detail": "Forbidden: Origin not allowed"})

    sec_fetch_site = request.headers.get("sec-fetch-site", "").lower()
    if sec_fetch_site == "cross-site":
        return JSONResponse(status_code=403, content={"detail": "Forbidden: Cross-site bootstrap forbidden"})

    client_id = request.headers.get("x-jarvis-client", "").strip().lower()
    if client_id != "hud":
        return JSONResponse(
            status_code=403,
            content={"detail": "Forbidden: Missing or invalid X-Jarvis-Client header"}
        )

    if not _check_bootstrap_rate_limit(client_host):
        return JSONResponse(
            status_code=429,
            content={"detail": "Too Many Requests: Rate limit exceeded for token bootstrap"}
        )

    current_api_key = getattr(config, "API_KEY", "")
    if not current_api_key:
        return JSONResponse(status_code=503, content={"detail": "No API key configured"})

    logger.info(f"[auth] Bootstrap token issued to client_host={client_host or '127.0.0.1'} (origin={origin or 'none'})")

    return {
        "status": "ok",
        "token": current_api_key,
        "token_type": "bearer",
    }


_AUTH_VERIFY_RATE_LIMIT = 60  # max 60 requests per minute
_auth_verify_tracker: dict[str, list[float]] = {}


def _check_auth_verify_rate_limit(client_ip: str) -> bool:
    now = time.time()
    ip_key = client_ip or "loopback"
    history = _auth_verify_tracker.setdefault(ip_key, [])
    cutoff = now - 60.0
    _auth_verify_tracker[ip_key] = [t for t in history if t > cutoff]
    if len(_auth_verify_tracker[ip_key]) >= _AUTH_VERIFY_RATE_LIMIT:
        return False
    _auth_verify_tracker[ip_key].append(now)
    return True


@app.get("/api/auth/verify")
async def verify_auth(request: Request):
    """Verify backend connectivity and Bearer token validity.

    Protected by security_and_auth_middleware — requests with invalid or missing
    Bearer tokens in LAN mode return 401 Unauthorized before reaching this handler.
    """
    client_host = getattr(request.client, "host", "") if request.client else ""
    if not _check_auth_verify_rate_limit(client_host):
        return JSONResponse(
            status_code=429,
            content={"detail": "Too Many Requests: Rate limit exceeded for auth verification"}
        )
    return {
        "authenticated": True,
        "lan_enabled": getattr(config, "ENABLE_LAN", False),
        "client_host": client_host,
        "engine": f"ollama/{TEXT_MODEL}",
        "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


def _check_database_connectivity() -> str:
    """Lightweight real SQLite connectivity check (SELECT 1). Never hardcoded."""
    try:
        import sqlite3
        from memory import DB_PATH
        with sqlite3.connect(DB_PATH, timeout=1.0) as conn:
            conn.execute("SELECT 1").fetchone()
        return "online"
    except Exception as e:
        logger.warning(f"[status] Database connectivity check failed: {e}")
        return "offline"


def _check_database_writable() -> bool:
    """Check if the SQLite database is writable without leaving test artifacts."""
    try:
        import sqlite3
        from memory import DB_PATH
        with sqlite3.connect(DB_PATH, timeout=1.0) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS _health_check (id INTEGER PRIMARY KEY, ts REAL)")
            conn.execute("INSERT OR REPLACE INTO _health_check (id, ts) VALUES (1, ?)", (time.time(),))
            conn.commit()
        return True
    except Exception as e:
        logger.warning(f"[health] Database writability check failed: {e}")
        return False


def _get_memory_item_count() -> int:
    """Return count of unified memories."""
    try:
        import sqlite3
        from memory import DB_PATH
        with sqlite3.connect(DB_PATH, timeout=1.0) as conn:
            cur = conn.execute("SELECT count(*) FROM unified_memories")
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0


def _get_active_project_path_safe() -> Optional[str]:
    """Retrieve active project path without side effects."""
    try:
        from app.conversation.context_manager import context_manager
        return context_manager.get_active_project_path()
    except Exception:
        return None


@app.get("/health")
@app.get("/status")
async def get_status(request: Request = None):
    if agent_process is not None:
        agent_alive = agent_process.poll() is None
    else:
        agent_alive = bool(agent_status.get("running", False))
    agent_status["running"] = agent_alive

    db_status = _check_database_connectivity()
    db_writable = _check_database_writable() if db_status == "online" else False

    try:
        await asyncio.to_thread(ollama.list)
        ollama_status = "online"
    except Exception as e:
        logger.warning(f"[status] Ollama check failed: {e}")
        ollama_status = "offline"

    # LiveKit server has been removed and replaced with local WebSocket voice pipeline
    livekit_status = "removed (local voice active)"
    from app.voice.local_voice_service import LocalVoiceService
    voice_svc = LocalVoiceService.get_instance()

    # Determine overall system health state
    if db_status != "online" or not db_writable:
        overall_status = "down"
    elif ollama_status != "online" or voice_status.get("stage") == "failed":
        overall_status = "degraded"
    else:
        overall_status = "ok"

    # Report token validity if client supplied an Authorization header (without exposing token)
    auth_header = request.headers.get("Authorization", "").strip() if request is not None else ""
    auth_valid = None
    if auth_header.startswith("Bearer ") and request is not None:
        auth_info = resolve_request_principal(request)
        auth_valid = bool(auth_info["authenticated"] and auth_info["auth_method"] in ("api_key", "device_token"))

    build_info = get_build_info()

    return {
        "overall_status":   overall_status,
        "version":          "1.0-rc1",
        "uptime_seconds":   round(time.time() - _SERVER_START_TIME, 2),
        "git_commit":       build_info["git_commit"],
        "branch":           build_info["branch"],
        "start_time":       build_info["start_time"],
        "build":            build_info,
        "backend":          "online",
        "agent":            "online" if agent_alive else "offline",
        "database":         db_status,
        "database_status": {
            "connected": db_status == "online",
            "writable": db_writable,
            "path": "jarvis_memory.db",
        },
        "ollama":           ollama_status,
        "gemini":           ollama_status,
        "ollama_status": {
            "reachable": ollama_status == "online",
            "model_name": TEXT_MODEL,
            "vision_model": VISION_MODEL or None,
        },
        "capabilities": {
            "text_chat":    ollama_status == "online",
            "voice_chat":   agent_alive and voice_is_ready(),
            "database":     db_status == "online",
            "vision":       bool(VISION_MODEL),
        },
        "livekit":          livekit_status,
        "lan_enabled":      getattr(config, "ENABLE_LAN", False),
        "authenticated":    auth_valid,
        "engine":           f"ollama/{TEXT_MODEL}",
        "voice_ready":      voice_is_ready(),
        "voice_stage":      voice_status["stage"],
        "voice_detail":     voice_status["detail"],
        "voice_status": {
            "stage": voice_status.get("stage", "not_started"),
            "stt_ready": voice_is_ready(),
            "tts_ready": voice_is_ready(),
            "device": getattr(voice_svc, "device", "cpu") if voice_svc else "cpu",
            "detail": voice_status.get("detail"),
        },
        "active_project":   _get_active_project_path_safe(),
        "memory_backend": {
            "type": "sqlite",
            "count": _get_memory_item_count(),
        },
        "agent_name":       "jarvis-local-voice",
        "text_model":       TEXT_MODEL,
        "vision_model":     VISION_MODEL or None,
        "vision_available": bool(VISION_MODEL),
        "agent_pid":        agent_status["pid"],
        "agent_started_at": agent_status["started_at"],
        "agent_restarts":   agent_status["restarts"],
        "timestamp":        datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    }


@app.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest, http_req: Request = None):
    sess_id = request.session_id or str(uuid.uuid4())
    request.session_id = sess_id
    if http_req is not None:
        allowed, resolved_principal, reason = authorize_session_request(
            http_req, sess_id, required_scope="chat", register_if_new=True
        )
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Chat session access denied ({reason}).")
        request.principal_id = resolved_principal
    elif not request.principal_id:
        request.principal_id = "desktop:loopback"

    eff_req_id = (
        request.request_id
        or (http_req.headers.get("X-Request-ID") if http_req else None)
        or (http_req.headers.get("X-Idempotency-Key") if http_req else None)
    )
    from app.core import device_trust
    eff_principal = request.principal_id or "desktop:loopback"
    eff_dev_id = device_trust.extract_device_id_from_principal(eff_principal)
    chat_scope = None
    if eff_req_id:
        chat_scope = device_trust.build_idempotency_scope_key(
            "chat:turn", device_id=eff_dev_id, session_id=sess_id
        )
        chat_hash = device_trust.compute_idempotency_payload_hash(
            "chat:turn", {"message": request.message}, session_id=sess_id
        )
        idem_state, cached = device_trust.begin_idempotent_request(
            eff_principal,
            chat_scope,
            eff_req_id,
            payload_hash=chat_hash,
            device_id=eff_dev_id,
            session_id=sess_id,
            logical_operation="chat:turn",
            is_mutating=True,
        )
        if idem_state == "completed" and cached is not None:
            replay_payload = dict(cached)
            replay_timings = dict(replay_payload.get("timings") or {})
            replay_timings["idempotent_replay"] = True
            replay_payload["timings"] = replay_timings
            return ChatResponse(**replay_payload)
        if idem_state == "in_flight":
            raise HTTPException(status_code=409, detail="Duplicate request_id is currently executing.")
        if idem_state == "payload_conflict":
            raise HTTPException(status_code=409, detail="request_id cannot be reused with modified message or session.")
        if idem_state in ("indeterminate", "cancelled"):
            raise HTTPException(
                status_code=409,
                detail=f"Prior request_id state is '{idem_state}'; submit a new request_id after verifying state.",
            )

    try:
        turn = await run_turn(request, source="text")
    except Exception as exc:
        if eff_req_id and chat_scope:
            device_trust.abort_idempotent_request(
                eff_principal,
                chat_scope,
                eff_req_id,
                outcome="indeterminate",
                pre_execution=False,
                detail=str(exc)[:120],
            )
        raise

    if turn.timings and turn.timings.get("error_status") == 503:
        if eff_req_id and chat_scope:
            device_trust.abort_idempotent_request(
                eff_principal,
                chat_scope,
                eff_req_id,
                outcome="failed",
                pre_execution=True,
                detail="llm_unavailable",
            )
        return JSONResponse(
            status_code=503,
            content={
                "error": "llm_unavailable",
                "detail": turn.response,
                "response": turn.response,
                "session_id": turn.session_id,
                "timestamp": turn.timestamp,
                "timings": turn.timings,
                "trace_id": turn.trace_id,
            },
        )
    resp_obj = ChatResponse(
        response=turn.response,
        session_id=turn.session_id,
        trace_id=turn.trace_id,
        model_used=turn.model_used,
        fallback_used=turn.fallback_used,
        intent=turn.intent.value if hasattr(turn.intent, 'value') else str(turn.intent),
        execution_path=turn.execution_path.value if hasattr(turn.execution_path, 'value') else str(turn.execution_path),
        timings=turn.timings,
        requires_confirmation=turn.requires_confirmation,
        timestamp=turn.timestamp or datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    )
    if eff_req_id and chat_scope:
        device_trust.complete_idempotent_request(
            eff_principal,
            chat_scope,
            eff_req_id,
            resp_obj.model_dump() if hasattr(resp_obj, "model_dump") else resp_obj.dict(),
        )
    return resp_obj


_UPLOAD_MEDIA_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
}


@app.post("/chat/upload", response_model=ChatResponse)
async def chat_upload(
    message: str = Form(""),
    session_id: str = Form(""),
    file: UploadFile = File(...),
    request: Request = None,
):
    """
    File-attachment counterpart to /chat, for the frontend's upload
    button (see app.js's sendMessageWithFile()). Two real, distinct
    pipelines depending on what was uploaded — Sections 7/8/9/12/13/14:

    - IMAGE (png/jpg/jpeg/webp): the actual image bytes are base64-
      encoded and sent to VISION_MODEL via ask_ollama_vision(), together
      with the user's text and recent conversation history. If a code/
      text file was uploaded earlier in this session and the user's
      message reads like a debugging request, that cached file's text
      is included too (Section 14 — combined image+code debugging).
      If no VISION_MODEL is configured, this returns an explicit,
      honest message rather than pretending to have looked at the
      image (Section 8/25).

    - EVERYTHING ELSE (code/text/pdf/docx): runs the existing
      code_analysis.analyze_file() structural/static check AND
      extracts the real text via code_analysis.extract_text_for_llm()
      so the LLM can actually answer free-form questions about it
      ("summarize this", "what are the requirements") on this and
      later turns — Section 12. The extracted text is cached
      per-session (see _remember_attachment) so those follow-up
      questions work even without re-uploading.

    Contract matches /chat's ChatResponse (response/session_id/
    timestamp) so the frontend needed no shape changes.
    """
    session_id = session_id or str(uuid.uuid4())
    if request is not None:
        allowed, _, reason = authorize_session_request(
            request, session_id, required_scope="chat", register_if_new=True
        )
        if not allowed:
            raise HTTPException(status_code=403, detail=f"Upload session access denied ({reason}).")
    proactive_engine.proactive_engine.note_user_activity()
    filename = file.filename or "uploaded_file"
    ext = os.path.splitext(filename)[1].lower()
    is_image = ext in code_analysis.IMAGE_EXTENSIONS
    now = lambda: datetime.now(timezone.utc).replace(tzinfo=None).isoformat()

    user_note = message.strip() or (f"(uploaded {filename})" if not is_image else "What do you see in this image?")
    logged_user_message = f"{user_note} [attached: {filename}]"

    # Stream in bounded 64KB chunks to protect RAM from exhaustion (25MB max cap)
    MAX_UPLOAD_LIMIT = 25 * 1024 * 1024
    if request:
        cl_hdr = request.headers.get("content-length")
        if cl_hdr:
            try:
                if int(cl_hdr) > MAX_UPLOAD_LIMIT:
                    raise HTTPException(
                        status_code=413,
                        detail="File too large. Maximum allowed upload size is 25 MB.",
                    )
            except ValueError:
                pass
    chunk_size = 64 * 1024
    chunks = []
    total_read = 0
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > MAX_UPLOAD_LIMIT:
            raise HTTPException(
                status_code=413,
                detail=f"File too large ({total_read:,} bytes). Maximum allowed upload size is 25 MB.",
            )
        chunks.append(chunk)
    contents = b"".join(chunks)

    # Validate upload safety, prohibited extensions, magic bytes, and page caps (Phase 4 Task 2)
    is_valid, clean_filename, detected_kind, val_err = document_intelligence.validate_upload(filename, contents)
    if not is_valid:
        err_reply = (
            f"I cannot accept '{clean_filename}': {val_err} "
            f"Please upload a supported image (PNG, JPEG, WebP) or document (PDF, DOCX, TXT, MD, code)."
        )
        save_message(session_id, "user", logged_user_message)
        save_message(session_id, "assistant", err_reply)
        await manager.broadcast({
            "type":       "message",
            "role":       "assistant",
            "content":    err_reply,
            "session_id": session_id,
            "timestamp":  now(),
        })
        return ChatResponse(response=err_reply, session_id=session_id, timestamp=now())

    filename = clean_filename
    is_image = (detected_kind == "image")

    # Persist an attachment marker in the message's own metadata (small
    # JSON, not the raw bytes) so /history and the frontend can render
    # an attachment tag / image thumbnail against this exact message —
    # Sections 1 & 10. The full image bytes live only in the in-memory
    # _session_attachments cache (see its docstring for why).
    attachment_meta = {"filename": filename, "kind": "image" if is_image else "file"}
    if is_image:
        attachment_meta["data_url_b64"] = base64.b64encode(contents).decode() if len(contents) <= 2_000_000 else None

    save_message(session_id, "user", logged_user_message, metadata={"attachment": attachment_meta})
    await manager.broadcast({
        "type":       "message",
        "role":       "user",
        "content":    logged_user_message,
        "session_id": session_id,
        "timestamp":  now(),
        "attachment": attachment_meta,
    })

    await state_manager.set_state(JarvisState.THINKING, manager.broadcast, detail=(
        "Inspecting the image..." if is_image else "Reading the file..."
    ))

    doc_telemetry = None
    try:
        if is_image:
            reply = await _handle_image_upload(session_id, filename, contents, message)
        else:
            try:
                reply = await asyncio.wait_for(
                    _handle_file_upload(session_id, filename, ext, contents, message),
                    timeout=15.0,
                )
            except asyncio.TimeoutError:
                reply = f"Document analysis for '{filename}' timed out after 15 seconds. Please try a smaller or simpler file."
            latest_doc = _recall_attachment(session_id, "document")
            doc_telemetry = (latest_doc or {}).get("telemetry")
    finally:
        await state_manager.set_state(JarvisState.IDLE, manager.broadcast, force=True)

    asst_meta = {}
    if doc_telemetry:
        asst_meta["telemetry"] = doc_telemetry
    save_message(session_id, "assistant", reply, metadata=asst_meta)
    await manager.broadcast({
        "type":       "message",
        "role":       "assistant",
        "content":    reply,
        "session_id": session_id,
        "timestamp":  now(),
        "telemetry":  doc_telemetry,
    })

    return ChatResponse(response=reply, session_id=session_id, timestamp=now())


async def _handle_image_upload(session_id: str, filename: str, contents: bytes, message: str) -> str:
    """Section 7/8/9: the real vision-model path for an uploaded image."""
    if len(contents) > code_analysis._MAX_BINARY_FILE_BYTES:
        return (
            f"That image is too large for me to inspect — {len(contents):,} bytes "
            f"(limit {code_analysis._MAX_BINARY_FILE_BYTES:,})."
        )

    if not VISION_MODEL:
        # Section 8/25: never fake it. Tell the user exactly what's
        # missing and how to fix it, and don't touch the "engine" field
        # or otherwise imply the image was looked at.
        return (
            "I received the image, but I can't actually analyze it yet — no "
            "vision-capable model is configured. Set the JARVIS_VISION_MODEL "
            "environment variable to a vision-capable Ollama model (e.g. \"llava\", "
            "\"llama3.2-vision\", or \"bakllava\") and make sure it's pulled "
            "(`ollama pull llava`), then restart the backend."
        )

    ext = os.path.splitext(filename)[1].lower()
    media_type = _UPLOAD_MEDIA_TYPES.get(ext, "image/png")

    # Documented rule for large images: PNG stays PNG (no lossy compression).
    # Downscale only when dimensions would exceed context budget (long side > 1600 px).
    # Preserves crispness for small text via Lanczos resampling.
    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(contents))
        orig_w, orig_h = img.size
        max_dim = max(orig_w, orig_h)
        if max_dim > 1600:
            scale = 1600.0 / max_dim
            new_w, new_h = int(orig_w * scale), int(orig_h * scale)
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img_format = "PNG" if ext == ".png" else ("JPEG" if ext in (".jpg", ".jpeg") else img.format or "PNG")
            img.save(buf, format=img_format)
            contents = buf.getvalue()
    except Exception as img_err:
        logger.warning(f"[VISION] Optional downscale skipped: {img_err}")

    b64 = base64.b64encode(contents).decode()

    # Section 14: if there's a recently-uploaded code/text file for this
    # session and the request reads like a debugging ask, hand the model
    # both — the image AND the actual source, not just one or the other.
    extra_context = None
    cached_doc = _recall_attachment(session_id, "document")
    if cached_doc and _mentions_any(message or "find the problem debug", ("code", "debug", "bug", "error", "problem", "fix", "wrong")):
        extra_context = f"File: {cached_doc['filename']}\n{cached_doc['text']}"

    replacement_note = _attachment_replacement_note(session_id, "image", filename)
    _remember_attachment(session_id, "image", filename, base64_data=b64, media_type=media_type)

    history = get_history(session_id, limit=8)
    try:
        reply = await asyncio.to_thread(
            ask_ollama_vision, message, [b64], history[:-1] if history else [], extra_context,
        )
    except Exception as e:
        log_event("error", f"Vision model call failed for {filename}: {e}")
        return (
            f"I couldn't reach the vision model ({VISION_MODEL}): {e}. "
            f"Is Ollama running with that model pulled?"
        )

    return reply + replacement_note


async def _handle_file_upload(session_id: str, filename: str, ext: str, contents: bytes, message: str) -> str:
    """P1 Phase 3 Document Intelligence:
    Multi-format extraction, classification, section-aware chunking,
    automatic executive summaries on bare upload, and bounded context Q&A."""
    doc_result = document_intelligence.extract_document(filename, contents)
    telemetry = doc_result.telemetry

    # If extraction failed completely
    if telemetry.get("extraction_status") == "failed" and not doc_result.raw_text.strip():
        return (
            f"I couldn't process '{doc_result.filename}': {doc_result.limitation_note or 'Unsupported or corrupted document format.'}"
        )

    # Scanned PDF handling with honest OCR check (Requirement 3.6)
    if doc_result.is_scanned:
        if not VISION_MODEL:
            return (
                f"I inspected '{doc_result.filename}'. It appears to be a scanned or image-based PDF "
                f"({doc_result.page_count or 1} page(s)) with no machine-readable text layer, and no "
                f"vision-capable model is currently configured to read it visually."
            )

        # Attempt visual rendering and OCR
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp.write(contents)
                tmp_path = tmp.name

            page_images = await asyncio.to_thread(code_analysis.render_pdf_pages_to_images, tmp_path)
            if not page_images:
                return (
                    f"I inspected '{doc_result.filename}'. It is a scanned PDF with no text layer, "
                    f"and page rendering failed (PyMuPDF could not extract page images)."
                )

            images_b64 = [base64.b64encode(img).decode("ascii") for img in page_images]
            history = get_history(session_id, limit=8)
            vision_prompt = (
                message.strip()
                or f"This is a scanned document ('{doc_result.filename}') with no machine-readable text layer. "
                   f"Read what is actually written on each page and produce a structured summary of its real content — "
                   f"do not invent anything not visibly present."
            )
            try:
                extracted_text = await asyncio.to_thread(
                    ask_ollama_vision, vision_prompt, images_b64, history[:-1] if history else [],
                )
                replacement_note = _attachment_replacement_note(session_id, "document", doc_result.filename)
                _remember_attachment(
                    session_id, "document", doc_result.filename,
                    text=extracted_text,
                    classification="Scanned Document",
                    chunks=[],
                    telemetry=telemetry,
                )
                return extracted_text + replacement_note
            except Exception as e:
                log_event("error", f"Vision OCR fallback failed for {filename}: {e}")
                return (
                    f"I inspected '{doc_result.filename}'. It appears to be a scanned PDF with no selectable text. "
                    f"I attempted visual reading via the configured vision model ({VISION_MODEL}), but Ollama returned an error: {e}. "
                    f"To enable visual OCR on scanned documents, please verify that a functional vision model is loaded in Ollama, "
                    f"or upload a document with an extractable text layer."
                )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    # Valid extracted text exists
    replacement_note = _attachment_replacement_note(session_id, "document", doc_result.filename)
    _remember_attachment(
        session_id, "document", doc_result.filename,
        text=doc_result.raw_text,
        classification=doc_result.classification,
        chunks=doc_result.chunks,
        structured_data=doc_result.structured_data,
        telemetry=telemetry,
    )

    history = get_history(session_id, limit=8)

    # Branch 1: User asked a specific question
    if message.strip():
        relevant_chunks = document_intelligence.retrieve_relevant_chunks(message, doc_result.chunks)
        qa_prompt = document_intelligence.build_document_qa_prompt(
            message, doc_result.filename, doc_result.classification, relevant_chunks,
        )
        try:
            t0 = time.perf_counter()
            reply = await asyncio.to_thread(
                ask_ollama, qa_prompt, history[:-1] if history else [],
            )
            telemetry["analysis_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            telemetry["analysis_status"] = "complete"
        except Exception as e:
            log_event("error", f"LLM document query failed for {doc_result.filename}: {e}")
            reply = f"I read the document, but encountered an error answering your question: {e}"
            telemetry["analysis_status"] = "failed"

        return reply + replacement_note

    # Branch 2: Bare upload without a prompt -> Automatic Document Understanding (Requirement 3.2)
    summary_prompt = document_intelligence.build_executive_summary_prompt(
        doc_result.filename, doc_result.classification, doc_result.raw_text,
        doc_result.chunks, doc_result.limitation_note,
    )
    try:
        t0 = time.perf_counter()
        reply = await asyncio.to_thread(
            ask_ollama, summary_prompt, history[:-1] if history else [],
        )
        telemetry["analysis_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        telemetry["analysis_status"] = "complete"
    except Exception as e:
        log_event("error", f"Automatic document analysis failed for {doc_result.filename}: {e}")
        # Fallback to structured extractive summary instead of a TODO scan
        sec_names = [c.section_title for c in doc_result.chunks[:5]]
        reply = (
            f"### Document Title\n{doc_result.filename}\n\n"
            f"### Document Type\n{doc_result.classification}\n\n"
            f"### Main Topic\nDocument uploaded with {len(doc_result.raw_text):,} characters across {len(doc_result.chunks)} section(s).\n\n"
            f"### Executive Summary\nExtracted content from '{doc_result.filename}'. Key sections identified: {', '.join(sec_names) if sec_names else 'General content'}.\n\n"
            f"### Important Findings\n- Document successfully extracted and indexed for contextual follow-up.\n"
            f"- Model synthesis was unavailable ({e}), but full text is cached in session memory.\n\n"
            f"### Key Concepts\n- Sections: {len(doc_result.chunks)}\n- Characters: {len(doc_result.raw_text):,}\n\n"
            f"### Limitations\n- Offline extractive fallback generated due to model unavailability.\n\n"
            f"### Relevant Follow-up Questions\n1. What are the key details in this document?\n2. Can you explain specific sections or methodology?\n3. Summarize specific findings."
        )
        telemetry["analysis_status"] = "fallback"

    return reply + replacement_note



@app.get("/state")
async def get_backend_state():
    """Current backend state machine snapshot — see state.py."""
    return state_manager.as_dict()


@app.get("/events")
async def events(limit: int = 20):
    return {"events": get_recent_events(limit=limit)}


# ── Proactive Intelligence (Section 19: minimal ON/OFF control) ────
class ProactiveToggleRequest(BaseModel):
    enabled: bool


@app.get("/proactive/status")
async def proactive_status():
    eng = proactive_engine.proactive_engine
    return {"enabled": eng.enabled, "running": eng.is_running()}


@app.post("/proactive/toggle")
async def proactive_toggle(request: ProactiveToggleRequest):
    eng = proactive_engine.proactive_engine
    enabled = eng.set_enabled(request.enabled)
    log_event("proactive_toggle", f"Proactive intelligence {'enabled' if enabled else 'disabled'}")
    return {"enabled": enabled}


@app.get("/proactive/events")
async def proactive_events(limit: int = 20):
    """Recent proactive events — mainly a debugging/inspection aid
    (Section 26); the durable record is memory.log_event(), same as
    every other JARVIS event."""
    return {"events": proactive_engine.proactive_engine.recent_events(limit=limit)}


# ── Context Awareness (Section 21: developer/debug inspection) ─────
@app.get("/context/debug")
async def context_debug(session_id: str = "default", include_screen: bool = False):
    """
    Section 21 — "create a way to inspect the current context
    internally... developer/debug functionality." Deliberately a plain
    REST endpoint, not a UI panel (Section 24 explicitly rules out a
    new dashboard). include_screen=True triggers exactly one on-demand
    screen_tools.analyze_screen() call, same as any other explicit
    screen-analysis request — never automatic.
    """
    ctx = context_engine.context_engine.gather(session_id, include_screen=include_screen)
    return {"context": ctx.to_dict(), "debug_text": ctx.to_debug_text()}


@app.get("/stats")
async def stats():
    return get_stats()


@app.get("/api/settings/cloud")
async def get_cloud_settings():
    """S13: Expose off-laptop cloud feature registry and global cloud permission status."""
    from app.config import CLOUD_USE_ENABLED, OFF_LAPTOP_FEATURES
    return {
        "cloud_use_enabled": CLOUD_USE_ENABLED,
        "features": OFF_LAPTOP_FEATURES,
    }


# ── Frontend (must be mounted LAST — after every API route above,
# so a request for an actual endpoint like /chat or /status is always
# matched by its own route first; only paths that don't match any API
# route fall through to serving a file from frontend/. html=True makes
# "/" itself serve frontend/index.html, and StaticFiles' own path
# traversal protection means this can't be used to read files outside
class NoCacheStaticFiles(StaticFiles):
    """Static file handler ensuring frontend JavaScript and HTML are never served stale from browser cache."""
    async def get_response(self, path: str, scope):
        frontend_dir = os.path.abspath(self.directory)
        target_path = os.path.abspath(os.path.join(frontend_dir, path))
        try:
            if os.path.commonpath([frontend_dir, target_path]) != frontend_dir:
                return JSONResponse(status_code=403, content={"detail": "Forbidden: Path traversal"})
        except ValueError:
            return JSONResponse(status_code=403, content={"detail": "Forbidden: Path traversal"})
        response = await super().get_response(path, scope)
        if path.endswith((".js", ".html", ".css", ".json")) or path in ("", "."):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

app.mount("/", NoCacheStaticFiles(directory="frontend", html=True), name="frontend")


# ── Entry Point ────────────────────────────────────────────
if __name__ == "__main__":
    from app.launcher import main as launcher_main
    launcher_main()
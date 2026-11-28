import asyncio
import logging
import platform
import shutil
import subprocess
import time
import webbrowser
from typing import Optional, Any

RunContext = Optional[Any]
import requests
import re
import os
import smtplib

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from app.ai.persona import say

logger = logging.getLogger("jarvis-tools")

# SAFETY GATE (Phase 2/11 audit fix)
# ------------------------------------------------------------
# agent.py hands this module's @function_tool()-decorated functions
# straight to LiveKit's raw Ollama function-calling — the model itself
# decides when to call them, with no human in the loop. tool_registry.py
# already classifies open_application and send_email as
# PermissionLevel.CONFIRM (real-world side effects: launching a program,
# sending mail on the user's behalf), and main.py's typed /chat pipeline
# already respects that — but the voice pipeline never consulted it,
# because agent.py runs in a SEPARATE OS PROCESS from the FastAPI
# backend that owns permission_manager/tool_registry (they only talk
# over HTTP — see BACKEND_URL below, same pattern backend_bridge_llm.py
# already uses for /chat and /voice/state). That gap is the literal
# "unauthorized tool execution" bug: a CONFIRM-tier tool executed
# immediately, unconditionally, the moment the raw LLM decided to call
# it, with zero possibility of a Deny.
#
# Fix: route CONFIRM-tier tools through the backend's existing
# /tools/run endpoint instead of performing the side effect inline.
# /tools/run applies the exact same permission_manager gate the typed
# pipeline uses and broadcasts the exact same Allow/Deny prompt to the
# frontend (renderConfirmationRequest in app.js) — voice gets the real
# CONFIRM flow for free, no new UI, no duplicated permission logic.
# SAFE tools (get_weather, search_web, open_website) are unaffected —
# they still run directly; that matches their own registered
# permission level and adds no unnecessary round-trip.
BACKEND_URL = "http://localhost:8000"


def _auth_headers() -> dict:
    try:
        from app.config import API_KEY
        if API_KEY:
            return {"Authorization": f"Bearer {API_KEY}"}
    except Exception:
        pass
    return {}


async def _run_via_permission_gate(tool_name: str, args: dict, spoken_ok: str) -> str:
    """Ask the backend to run a CONFIRM-tier tool through tool_registry/
    permission_manager instead of running it here directly. Returns a
    sentence JARVIS can speak immediately — the tool itself does not
    execute until the user taps Allow in the UI (see
    renderConfirmationRequest -> POST /confirmations/{id} -> main.py's
    resolve_confirmation_endpoint, which is what actually calls
    tool_registry.run_tool(auto_approved=True)). This function never
    blocks waiting for that decision — a voice turn can't sit there
    for an arbitrarily long UI-driven wait, and it doesn't need to:
    JARVIS just needs to tell the user it's waiting on them.
    """
    import aiohttp

    try:
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"{BACKEND_URL}/tools/run",
                json={"tool": tool_name, "args": args},
                headers=_auth_headers(),
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
    except Exception as e:
        logging.error(f"[tools] Permission-gated call to '{tool_name}' failed: {e}")
        return say("tools_perm_unreachable", tool_name=tool_name, error=str(e))

    status = data.get("status")
    if status == "pending_confirmation":
        # This IS the correct, safe outcome for a CONFIRM tool — not a
        # failure. The confirmation card is already on screen; JARVIS
        # says so instead of claiming the action happened.
        return data.get("message") or say("tools_perm_confirm_needed", tool_name=tool_name)
    if status == "blocked":
        return data.get("message") or say("tools_perm_blocked", tool_name=tool_name)
    if status == "error":
        return say("tools_perm_error", message=data.get('message', 'unknown error'))
    # status == "ok" — SAFE-classified at the registry level after all
    # (dynamic_classifier can relax nothing below the tool's own
    # registered ceiling, but a future SAFE-reclassification is still
    # handled correctly here rather than assumed impossible).
    result = data.get("result")
    return str(result) if result is not None else spoken_ok


async def get_weather(
    context: RunContext,
    city: str) -> str:
    """
    Get the current weather for a given location.
    """
    try:
        response = requests.get(
            f"https://wttr.in/{city}?format=3")
        if response.status_code == 200:
            logging.info(f"Weather for {city}: {response.text.strip()}")
            return response.text.strip()
        else:
            logging.error(f"Failed to get weather for {city}. Status code: {response.status_code}")
            return f"Could not retrieve weather for {city}."
    except Exception as e:
        logging.error(f"Error retrieving weather for {city}: {e}")
        return f"An error occurred while retrieving weather for {city}."

def _clean_search_query(raw_query: str) -> str:
    q = raw_query.strip().strip('"\'')
    q = re.sub(r"^(?:please\s+)?(?:search(?:\s+the\s+web)?(?:\s+for)?|look\s+up|google|find\s+(?:me\s+)?(?:information|news)?\s*(?:on|about)?)\s*", "", q, flags=re.IGNORECASE)
    q = re.sub(r"[?!.]+$", "", q).strip()
    return q or raw_query.strip()


def _is_conversational_non_search(query: str) -> bool:
    q = query.lower().strip()
    # Strip leading assistant names / greetings
    q = re.sub(r"^(?:(?:hey|hi|hello)\s+)?jarvis[,:\s]*", "", q).strip()
    patterns = [
        r"^(?:hello|hi|hey|good\s+(?:morning|afternoon|evening|night))$",
        r"^(?:can\s+you\s+hear\s+me|are\s+you\s+there|do\s+you\s+hear\s+me)\??$",
        r"^(?:can\s+you\s+help\s+me|what\s+can\s+you\s+do(?:\s+for\s+me)?|who\s+are\s+you|what\s+are\s+your\s+capabilities)\??$",
        r"^(?:(?:what\s+is|what's|calculate|how\s+much\s+is)\s+)?\d+\s*(?:plus|\+|\-|minus|\*|times|divided\s+by|\/)\s*\d+\??$",
        r"^(?:tell\s+me\s+a\s+joke|make\s+me\s+laugh|say\s+something\s+funny)\??$",
        r"^(?:can\s+you\s+cheer\s+me\s+up|cheer\s+me\s+up)\??$",
        r"^(?:can\s+you\s+sing(?:\s+for\s+me)?|sing(?:\s+me)?\s+a\s+song|sing\s+something)\??$",
    ]
    return any(re.search(pat, q) for pat in patterns)


from app.tools.web_search import (
    search_duckduckgo_html as _shared_search_ddg_html,
    search_wikipedia as _shared_search_wikipedia,
    unified_web_search,
)


def _search_ddg_html(query: str, max_results: int = 5) -> list[dict]:
    try:
        results = _shared_search_ddg_html(query, max_results=max_results)
        return [r.to_dict() for r in results]
    except Exception as e:
        logging.warning(f"[search_web] DuckDuckGo search failed for '{query}': {e}")
        return []


def _search_wikipedia(query: str) -> list[dict]:
    try:
        results = _shared_search_wikipedia(query, max_results=3)
        return [r.to_dict() for r in results]
    except Exception as e:
        logging.warning(f"[search_web] Wikipedia search failed for '{query}': {e}")
        return []


async def search_web(
    context: RunContext,
    query: str) -> str:
    """
    Search the live web for current external information, news, recent events, or specific research topics explicitly requested by the user.
    Do NOT use this tool for greetings, casual chat, math calculations, jokes, encouragement, singing, or questions about JARVIS's own capabilities.
    """
    clean_query = _clean_search_query(query)

    # Check conversational guard
    if _is_conversational_non_search(query) or _is_conversational_non_search(clean_query):
        logging.info(f"[search_web] Non-search conversational query received: '{query}', redirecting to direct response.")
        return "This query is a direct conversational question for JARVIS. Please answer the user directly with your internal knowledge and personality without web search."

    logging.info(f"[search_web] Executing unified search for: '{clean_query}' (raw: '{query}')")
    response = await asyncio.to_thread(unified_web_search, clean_query, 5)

    if response.results:
        formatted = []
        if response.notice:
            formatted.append(f"[{response.notice}]")
        formatted.append(f"Search results for '{clean_query}':")
        for idx, r in enumerate(response.results, start=1):
            title = r.title.strip()
            snippet = r.snippet.strip()
            link = r.link.strip()
            if link:
                formatted.append(f"{idx}. {title}: {snippet} [Source: {link}]")
            else:
                formatted.append(f"{idx}. {title}: {snippet}")
        output = "\n".join(formatted)
        logging.info(f"[search_web] Retrieved {len(response.results)} results for '{clean_query}' via {response.provider_used}")
        return output

    # If all tiers failed or were blocked
    error_msg = response.error or "Search blocked: unable to retrieve results from web search or encyclopedic fallback."
    logging.error(f"[search_web] All search providers failed for '{clean_query}': {error_msg}")
    return error_msg


# Map common spoken app names to how they're actually launched on each OS.
# Extend this as you need more apps — the key is what the LLM will pass in
# (lowercased), the value is per-platform launch info.
_APP_LAUNCH_MAP = {
    "chrome": {
        "windows": ["chrome"],
        "darwin":  ["open", "-a", "Google Chrome"],
        "linux":   ["google-chrome"],
    },
    "google chrome": {
        "windows": ["chrome"],
        "darwin":  ["open", "-a", "Google Chrome"],
        "linux":   ["google-chrome"],
    },
    "notepad": {
        "windows": ["notepad"],
    },
    "calculator": {
        "windows": ["calc"],
        "darwin":  ["open", "-a", "Calculator"],
        "linux":   ["gnome-calculator"],
    },
    "calc": {
        "windows": ["calc"],
        "darwin":  ["open", "-a", "Calculator"],
        "linux":   ["gnome-calculator"],
    },
    "explorer": {
        "windows": ["explorer"],
    },
    "file explorer": {
        "windows": ["explorer"],
    },
    # Added: "open VS Code" previously had no mapping at all, so the
    # launch path could never succeed for it no matter what the caller
    # did. `code` is the launcher shim VS Code installs on PATH; it
    # accepts an optional folder/file argument (see _split_launch_target).
    "vs code": {
        "windows": ["code"],
        "darwin":  ["open", "-a", "Visual Studio Code"],
        "linux":   ["code"],
    },
    "vscode": {
        "windows": ["code"],
        "darwin":  ["open", "-a", "Visual Studio Code"],
        "linux":   ["code"],
    },
    "visual studio code": {
        "windows": ["code"],
        "darwin":  ["open", "-a", "Visual Studio Code"],
        "linux":   ["code"],
    },
    "terminal": {
        "windows": ["wt"],
        "darwin":  ["open", "-a", "Terminal"],
        "linux":   ["x-terminal-emulator"],
    },
    "powershell": {
        "windows": ["powershell"],
    },
    "cmd": {
        "windows": ["cmd"],
    },
    "spotify": {
        "windows": ["spotify"],
        "darwin":  ["open", "-a", "Spotify"],
        "linux":   ["spotify"],
    },
}

# Process image names to look for when verifying that an app ACTUALLY
# started. Deliberately a list per app: the command used to launch and
# the process that ends up running are frequently not the same thing.
# Windows 11's Calculator is the clearest example — `calc.exe` is a
# tiny shim that spawns CalculatorApp.exe and then EXITS immediately,
# so checking for "calc" would report failure for a calculator that is
# sitting open on screen. VS Code's `code` shim behaves the same way,
# launching Code.exe and returning.
_APP_PROCESS_NAMES = {
    "chrome":              ("chrome.exe", "google chrome", "chrome"),
    "google chrome":       ("chrome.exe", "google chrome", "chrome"),
    "notepad":             ("notepad.exe", "notepad"),
    "calculator":          ("calculatorapp.exe", "calculator.exe", "calc.exe", "gnome-calculator", "calculator"),
    "calc":                ("calculatorapp.exe", "calculator.exe", "calc.exe", "gnome-calculator", "calculator"),
    "explorer":            ("explorer.exe", "explorer"),
    "file explorer":       ("explorer.exe", "explorer"),
    "vs code":             ("code.exe", "code"),
    "vscode":              ("code.exe", "code"),
    "visual studio code":  ("code.exe", "code"),
    "terminal":            ("windowsterminal.exe", "wt.exe", "cmd.exe", "powershell.exe"),
    "powershell":          ("powershell.exe", "pwsh.exe"),
    "cmd":                 ("cmd.exe",),
    "spotify":             ("spotify.exe", "spotify"),
}

# How long to wait for a launched GUI app to appear in the process
# table. A cold-start Electron app (VS Code) routinely needs a couple of
# seconds; this is a bounded verification poll that returns as soon as
# the process appears, NOT a fixed sleep.
_LAUNCH_VERIFY_TIMEOUT = 8.0
_LAUNCH_VERIFY_INTERVAL = 0.25


def _running_process_names() -> set:
    """Lowercased names of every process we can currently see, or None
    if psutil is unavailable (verification then honestly reports that it
    could not be performed rather than assuming success)."""
    try:
        import psutil
    except ImportError:
        return None
    names = set()
    try:
        for p in psutil.process_iter(["name"]):
            name = (p.info.get("name") or "").lower()
            if name:
                names.add(name)
    except Exception as e:
        logging.warning(f"[tools] Could not enumerate processes: {e}")
        return None
    return names


def _verify_launch(app_key: str, names_before) -> dict:
    """Poll for a process matching `app_key` to appear.

    Returns a structured result (Issue 12): status is one of
        "verified" - the process is genuinely running now
        "requested" - launched, but we cannot confirm it (no psutil, or
                      no known process name for this app)
        "failed"    - nothing matching ever appeared within the budget
    "requested" is never reported to the user as success.
    """
    expected = _APP_PROCESS_NAMES.get(app_key)
    if not expected:
        return {"status": "requested", "reason": f"No known process name for '{app_key}' to verify against."}
    if names_before is None:
        return {"status": "requested", "reason": "psutil is not available, so the launch could not be verified."}

    deadline = time.monotonic() + _LAUNCH_VERIFY_TIMEOUT
    while time.monotonic() < deadline:
        names_now = _running_process_names()
        if names_now is None:
            return {"status": "requested", "reason": "Process list became unreadable during verification."}
        for candidate in expected:
            if candidate in names_now:
                # Already-running counts as verified-open: the user asked
                # for the app to be open, and it is. Saying "failed"
                # because we didn't create the process would be wrong.
                already = candidate in names_before
                return {"status": "verified", "process": candidate, "already_running": already}
        time.sleep(_LAUNCH_VERIFY_INTERVAL)

    return {
        "status": "failed",
        "reason": f"No process matching {'/'.join(expected)} appeared within {_LAUNCH_VERIFY_TIMEOUT:.0f}s.",
    }


def _split_launch_target(app_name: str):
    """Separate an app name from an optional path argument, e.g.
    "vs code C:\\Users\\me\\Desktop\\LiveScreen" -> ("vs code", "C:\\...").
    Only splits on a token that looks like a real filesystem path that
    EXISTS — an app whose name merely contains spaces ("visual studio
    code") is never mangled, and a folder that isn't there is reported
    rather than silently dropped."""
    raw = app_name.strip()
    key = raw.lower()
    clean_key = re.sub(r'^(?:the|my|an|a)\s+', '', key).strip()
    clean_key = re.sub(r'\s+(?:app|application|program)$', '', clean_key).strip()
    if clean_key in _APP_LAUNCH_MAP:
        return clean_key, None
    if key in _APP_LAUNCH_MAP:
        return key, None
    parts = raw.split()
    for split_at in range(len(parts) - 1, 0, -1):
        candidate_key = " ".join(parts[:split_at]).lower()
        cand_clean = re.sub(r'^(?:the|my|an|a)\s+', '', candidate_key).strip()
        cand_clean = re.sub(r'\s+(?:app|application|program)$', '', cand_clean).strip()
        if cand_clean in _APP_LAUNCH_MAP:
            target = " ".join(parts[split_at:]).strip('"')
            if target.lower() in ("app", "application", "program"):
                return cand_clean, None
            return cand_clean, (target or None)
        if candidate_key in _APP_LAUNCH_MAP:
            target = " ".join(parts[split_at:]).strip('"')
            if target.lower() in ("app", "application", "program"):
                return candidate_key, None
            return candidate_key, (target or None)
    return clean_key or key, None


def _resolve_executable(cmd_target: str) -> Optional[str]:
    """Resolve an executable path safely without relying on shell=True.

    Searches:
    1. Direct filesystem check if cmd_target is an existing path.
    2. PATH lookup via shutil.which (resolves .exe, .cmd, .bat on Windows).
    3. Windows App Paths registry lookup (HKCU and HKLM).
    4. Well-known fallback install locations for standard applications.
    """
    if not cmd_target:
        return None

    if os.path.isfile(cmd_target):
        return os.path.abspath(cmd_target)

    found = shutil.which(cmd_target)
    if found:
        return found

    if platform.system().lower() == "windows":
        try:
            import winreg
            candidate_names = [cmd_target]
            if not cmd_target.lower().endswith(".exe"):
                candidate_names.append(f"{cmd_target}.exe")

            for name in candidate_names:
                for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    try:
                        with winreg.OpenKey(
                            root,
                            rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name}",
                        ) as key:
                            val, _ = winreg.QueryValueEx(key, "")
                            if val:
                                cleaned = val.strip(' "')
                                if os.path.isfile(cleaned):
                                    return cleaned
                    except OSError:
                        pass
        except Exception as e:
            logging.debug(f"[tools] Registry check failed for {cmd_target}: {e}")

        # Well-known fallback locations
        lower_target = cmd_target.lower()
        if lower_target in ("chrome", "chrome.exe"):
            for env_var in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
                base_dir = os.environ.get(env_var)
                if base_dir:
                    candidate = os.path.join(base_dir, "Google", "Chrome", "Application", "chrome.exe")
                    if os.path.isfile(candidate):
                        return candidate

    return None


def _do_open_application(app_name: str) -> str:
    """The actual launch side effect, with real verification.

    ISSUE 3 ROOT CAUSE: this used to return f"Opened {app_name}." as
    soon as subprocess.Popen() returned. Popen succeeding only means
    the OS accepted the request to create a process — it says nothing
    about whether the application started, and for shim launchers
    (calc.exe, code) the spawned process exits within milliseconds by
    design. So "Opened Calculator." was reported for launches that
    never produced a Calculator, and for apps with no mapping at all.

    Now: launch, then poll the real process table until the app is
    actually present (or the budget expires), and report "requested" /
    "verified" / "failed" honestly. Still synchronous — tool_registry
    .run_tool() handles sync handlers, and the poll is bounded.

    Permission behaviour is untouched: this function is only ever
    reached after permission_manager has approved a CONFIRM.

    SECURITY (Phase 1B): All launches use tokenized argument lists with
    shell=False. No shell string concatenation is performed, preventing
    arbitrary command execution.
    """
    key, launch_target = _split_launch_target(app_name)
    system = platform.system().lower()  # "windows", "darwin", "linux"

    entry = _APP_LAUNCH_MAP.get(key)
    if not entry:
        logging.warning(f"[tools] No launch mapping for app '{app_name}'")
        return (
            f"I don't have a way to open '{app_name}' yet — that application "
            f"isn't configured in my launch list."
        )

    cmd = entry.get(system)
    if not cmd:
        logging.warning(f"[tools] '{app_name}' has no launch command for OS '{system}'")
        return f"I don't know how to open '{app_name}' on this operating system."

    # Reject invalid control characters in launch target
    if launch_target:
        if any(c in launch_target for c in ("\x00", "\r", "\n")):
            logging.warning(f"[tools] Launch target contains invalid control characters: {launch_target!r}")
            return say("tools_launch_invalid_path", app_name=key)

    # A path argument the user named must exist, or the launch is
    # reported as failed rather than quietly opening the app on nothing
    # ("open VS Code with the LiveScreen project on my desktop" must not
    # claim success if that folder isn't there).
    if launch_target and not os.path.exists(launch_target):
        logging.warning(f"[tools] Launch target does not exist: {launch_target}")
        return say("tools_launch_path_not_found", app_name=key, path=launch_target)

    # Normalize command tokens: if cmd starts with "start", strip it on Windows
    # because we launch with shell=False using argument lists.
    cmd_tokens = list(cmd)
    if system == "windows" and cmd_tokens and cmd_tokens[0].lower() == "start":
        cmd_tokens = cmd_tokens[1:]

    if not cmd_tokens:
        logging.warning(f"[tools] Launch command for '{key}' is empty after normalizing")
        return f"I don't know how to open '{key}' on this operating system."

    target_exe = cmd_tokens[0]
    resolved_exe = _resolve_executable(target_exe) or target_exe
    full_args = [resolved_exe] + cmd_tokens[1:]
    if launch_target:
        full_args.append(launch_target)

    names_before = _running_process_names()

    # If the application is already running, report its state rather than spawning duplicate instances
    expected = _APP_PROCESS_NAMES.get(key)
    if expected and names_before:
        already_proc = next((c for c in expected if c in names_before), None)
        if already_proc:
            logging.info(f"[tools] '{key}' is already running ({already_proc}), skipping redundant spawn")
            where = f" with {launch_target}" if launch_target else ""
            return say("tools_launch_already_running", app_name=key.title(), where=where)

    try:
        from app.tools.terminal_tools import get_sanitized_subprocess_env
        subprocess.Popen(full_args, env=get_sanitized_subprocess_env(), shell=False)
        logging.info(f"[tools] Launch requested for '{key}' via {full_args} (target={launch_target!r})")
    except Exception as e:
        logging.error(f"[tools] Failed to launch '{app_name}': {e}")
        return say("tools_launch_failed", app_name=key, error=str(e))

    verification = _verify_launch(key, names_before)
    logging.info(f"[tools] Launch verification for '{key}': {verification}")

    where = f" with {launch_target}" if launch_target else ""
    if verification["status"] == "verified":
        if verification.get("already_running"):
            return say("tools_launch_already_running", app_name=key.title(), where=where)
        return say("tools_launch_opened", app_name=key, where=where, process=verification['process'])
    if verification["status"] == "requested":
        # Explicitly NOT a success claim.
        return say("tools_launch_unconfirmed", app_name=key, where=where, reason=verification['reason'])
    return say("tools_launch_not_started", app_name=key, where=where, reason=verification['reason'])


def _do_close_application(app_name: str) -> str:
    """Close a running desktop application by name, with verification.

    Checks if the process is running, terminates matching processes cleanly,
    and verifies that the process exited before reporting success.
    """
    key, _ = _split_launch_target(app_name)
    key_clean = (key or "").strip().lower()
    if not key_clean or key_clean in ("it", "this", "that", "something", "the app", "app"):
        return say("tools_close_which")

    # Guard against closing essential or critical system processes
    _CRITICAL_SYSTEM_PROCESSES = {
        "explorer", "file explorer", "svchost", "csrss", "lsass", "smss",
        "winlogon", "services", "system", "idle", "dwm", "registry",
        "spoolsv", "conhost", "taskhostw", "sihost", "fontdrvhost"
    }
    if key_clean in _CRITICAL_SYSTEM_PROCESSES:
        return say("tools_close_critical", app_name=key_clean.title())

    expected = _APP_PROCESS_NAMES.get(key_clean)
    if not expected:
        expected = (f"{key_clean}.exe", key_clean)

    try:
        import psutil
    except ImportError:
        return f"I cannot verify or close '{app_name}' because psutil is not available."

    matching_procs = []
    try:
        for p in psutil.process_iter(["pid", "name"]):
            p_name = (p.info.get("name") or "").lower()
            if p_name in expected:
                matching_procs.append(p)
    except Exception as e:
        logging.warning(f"[tools] Could not search processes to close '{key_clean}': {e}")
        return say("tools_close_proc_err", app_name=key_clean, error=str(e))

    if not matching_procs:
        return say("tools_close_not_running", app_name=key_clean.title())

    # Attempt graceful termination
    for p in matching_procs:
        try:
            p.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    # Verification: poll up to 3s to confirm termination
    deadline = time.monotonic() + 3.0
    still_alive = True
    while time.monotonic() < deadline:
        alive_count = 0
        for p in matching_procs:
            try:
                if p.is_running() and p.status() != psutil.STATUS_ZOMBIE:
                    alive_count += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        if alive_count == 0:
            still_alive = False
            break
        time.sleep(0.2)

    # Force kill if still running after graceful timeout
    if still_alive:
        for p in matching_procs:
            try:
                if p.is_running():
                    p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        time.sleep(0.5)
        names_now = _running_process_names()
        if names_now is not None and not any(cand in names_now for cand in expected):
            still_alive = False

    if still_alive:
        return say("tools_close_failed", app_name=key_clean.title())
    return say("tools_close_done", app_name=key_clean.title())


async def open_application(
    context: RunContext,
    app_name: str) -> str:
    """
    Open a desktop application by name, e.g. "chrome", "notepad", "calculator".
    Use this whenever the user asks JARVIS to open, launch, or start a program.
    All applications require user approval via the permission gate before execution.
    """
    return await _run_via_permission_gate(
        "open_application",
        {"app_name": app_name},
        spoken_ok=f"Opened {app_name}.",
    )


async def close_application(
    context: RunContext,
    app_name: str) -> str:
    """
    Close a running desktop application by name, e.g. "chrome", "notepad", "calculator".
    Use this whenever the user asks JARVIS to close, quit, or exit an application.
    """
    key, _ = _split_launch_target((app_name or "").strip().lower())
    if key in _APP_LAUNCH_MAP:
        return await asyncio.to_thread(_do_close_application, app_name)

    return await _run_via_permission_gate(
        "close_application",
        {"app_name": app_name},
        spoken_ok=f"Closed {app_name}.",
    )


# Common spoken site names that don't map cleanly to "name.com" (either
# the brand name differs from the domain, or it's genuinely ambiguous).
# Anything not in here just gets ".com" appended — good enough for most
# well-known sites without needing an exhaustive list.
_WEBSITE_ALIASES = {
    "youtube":   "youtube.com",
    "google":    "google.com",
    "gmail":     "mail.google.com",
    "github":    "github.com",
    "reddit":    "reddit.com",
    "amazon":    "amazon.com",
    "wikipedia": "wikipedia.org",
    "twitter":   "twitter.com",
    "x":         "x.com",
    "facebook":  "facebook.com",
    "instagram": "instagram.com",
    "netflix":   "netflix.com",
    "linkedin":  "linkedin.com",
}


def _validate_url(raw_url: str) -> Optional[str]:
    """Validate and sanitize URL scheme (DEF-SEC-02). Strictly permits http and https."""
    from urllib.parse import urlparse
    try:
        parsed = urlparse(raw_url)
        if parsed.scheme.lower() not in ("http", "https"):
            return None
        if not parsed.netloc:
            return None
        return raw_url
    except Exception:
        return None


async def _do_open_website(url: str, **kwargs) -> str:
    """The actual website open side effect. Run after confirmation gate."""
    valid_url = _validate_url(url)
    if not valid_url:
        return f"Invalid or disallowed URL scheme: {url}. Only HTTP and HTTPS URLs are permitted."
    try:
        opened = webbrowser.open(valid_url)
        if not opened:
            logging.warning(f"[tools] webbrowser.open() returned False for {valid_url}")
            return f"I attempted to open {valid_url} but the browser didn't launch — please check your default browser setting."
        logging.info(f"[tools] Opened website: {valid_url}")
        return f"Opened {valid_url}."
    except Exception as e:
        logging.error(f"[tools] Failed to open website '{valid_url}': {e}")
        return f"I tried to open {valid_url} but it failed: {e}"


async def open_website(
    context: RunContext,
    site_name: str) -> str:
    """
    Open a website in the user's default browser, e.g. "YouTube",
    "Gmail", "github.com". Requires explicit confirmation gate and
    scheme validation (DEF-SEC-02).
    """
    raw = site_name.strip()
    if raw.startswith("http://") or raw.startswith("https://"):
        target_url = raw
    else:
        raw_lower = raw.lower()
        key = raw_lower.replace("www.", "").split("/")[0].split(".")[0] if "." in raw_lower else raw_lower
        if key in _WEBSITE_ALIASES:
            target_url = f"https://{_WEBSITE_ALIASES[key]}"
        elif "." in raw_lower:
            target_url = f"https://{raw_lower}"
        else:
            target_url = f"https://{raw_lower}.com"

    valid_url = _validate_url(target_url)
    if not valid_url:
        return say("tools_url_disallowed", site_name=site_name)

    return await _run_via_permission_gate(
        "open_website",
        {"url": valid_url},
        spoken_ok=f"Opened {valid_url}.",
    )


async def _do_send_email(
    to_email: str,
    subject: str,
    message: str,
    cc_email: Optional[str] = None,
) -> str:
    """The actual send side effect. Requires explicit user confirmation via tool_registry."""
    if not to_email or "@" not in to_email:
        return "Invalid recipient email address."
    if not subject:
        return "Email subject cannot be empty."
    if not message:
        return "Email message body cannot be empty."

    from app.config import GMAIL_USER, GMAIL_APP_PASSWORD
    if not GMAIL_USER or not GMAIL_APP_PASSWORD:
        return "Gmail credentials not configured in environment (GMAIL_USER or GMAIL_APP_PASSWORD missing)."

    try:
        def _send_sync():
            msg = MIMEMultipart()
            msg["From"] = GMAIL_USER
            msg["To"] = to_email
            msg["Subject"] = subject
            recipients = [to_email]
            if cc_email:
                msg["Cc"] = cc_email
                recipients.append(cc_email)
            msg.attach(MIMEText(message, "plain"))

            with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
                server.starttls()
                server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
                server.sendmail(GMAIL_USER, recipients, msg.as_string())

        await asyncio.to_thread(_send_sync)
        return f"Email sent successfully to {to_email}."
    except smtplib.SMTPAuthenticationError:
        return "Gmail authentication failed. Please verify your GMAIL_USER and GMAIL_APP_PASSWORD."
    except Exception as e:
        logger.error(f"[tools] Email sending failed: {e}")
        return f"Email sending failed: {e}"


async def send_email(
    context: RunContext,
    to_email: str,
    subject: str,
    message: str,
    cc_email: Optional[str] = None,
) -> str:
    """Send an email via the configured Gmail account with mandatory user confirmation."""
    if not to_email or "@" not in to_email or not subject or not message:
        return say("tools_email_invalid")

    args = {"to_email": to_email, "subject": subject, "message": message}
    if cc_email:
        args["cc_email"] = cc_email
    return await _run_via_permission_gate(
        "send_email",
        args,
        spoken_ok=f"Email sent successfully to {to_email}.",
    )
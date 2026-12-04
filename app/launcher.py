"""
J.A.R.V.I.S. 2.0 Unified Launcher & Automatic Browser Coordinator
=================================================================
Ensures a reliable startup experience:
1. Pre-flight check: detects if J.A.R.V.I.S. is already running on port 8000.
   - If running, immediately opens the browser and avoids duplicate processes.
   - If stale/unresponsive, cleans up the port to allow binding.
2. Ollama pre-flight & auto-start: verifies Ollama on port 11434.
   - If stopped, automatically starts 'ollama serve' in background and waits.
3. Automated Browser Opener:
   - Polls http://127.0.0.1:8000/ with a bounded health-check loop.
   - The instant HTTP 200 is returned, opens the default browser to the HUD.
   - Does NOT open the browser if the backend fails to start.
4. Foreground Uvicorn Execution:
   - Keeps the terminal window active with live logs, requests, and errors.
"""

import os
import ssl
import sys
import time
import socket
import shutil
import threading
import subprocess
import webbrowser
import urllib.request
from typing import Optional

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
import app.config as config


def get_local_ip() -> str:
    """Detect primary LAN IP address for Android companion access."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def is_url_healthy(url: str, timeout: float = 1.0, ca_file: Optional[str] = None) -> bool:
    """Check if a URL responds with HTTP 200 using verified TLS when HTTPS is configured."""
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "JARVIS-Launcher-HealthCheck/2.0"}
        )
        ctx = None
        if url.lower().startswith("https://") and ca_file:
            ctx = ssl.create_default_context(cafile=ca_file)
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.status == 200
    except Exception:
        return False


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Check if a local TCP port is currently open and bound."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


from app.core.process_guard import (
    free_port_if_stale,
    verify_jarvis_process,
    safe_terminate_process,
)


def find_ollama_executable() -> Optional[str]:
    """Locate the ollama binary on the system."""
    # 1. Check PATH
    which_path = shutil.which("ollama")
    if which_path and os.path.isfile(which_path):
        return which_path

    # 2. Check standard Windows installation paths
    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
        r"C:\Users\USER\AppData\Local\Programs\Ollama\ollama.exe",
        os.path.expandvars(r"%PROGRAMFILES%\Ollama\ollama.exe"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


def ensure_ollama_running(timeout_seconds: float = 25.0) -> bool:
    """Verify Ollama is responding; attempt auto-start if offline."""
    ollama_url = f"{getattr(config, 'OLLAMA_BASE_URL', 'http://127.0.0.1:11434')}/api/tags"
    if is_url_healthy(ollama_url, timeout=1.5):
        print(f"      Ollama server is online and responding ({ollama_url}).")
        return True

    print("      Ollama is not responding. Attempting to start Ollama server...")
    ollama_bin = find_ollama_executable()
    if not ollama_bin:
        print("      WARNING: Ollama executable not found. Install from https://ollama.com if desired.")
        return False

    try:
        # Start detached in the background
        flags = 0
        if sys.platform == "win32":
            flags = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS

        subprocess.Popen(
            [ollama_bin, "serve"],
            creationflags=flags,
            close_fds=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as e:
        print(f"      WARNING: Could not spawn Ollama process: {e}")
        return False

    # Poll until ready
    start_time = time.time()
    while time.time() - start_time < timeout_seconds:
        time.sleep(0.5)
        if is_url_healthy(ollama_url, timeout=1.0):
            print("      Ollama server started and responding.")
            return True

    print(f"      WARNING: Ollama server did not respond within {int(timeout_seconds)}s.")
    return False


def _browser_launch_worker(target_url: str, timeout_seconds: float = 60.0, ca_file: Optional[str] = None):
    """Background worker that waits for the frontend to return HTTP 200, then opens browser."""
    start_time = time.time()
    while time.time() - start_time < timeout_seconds:
        time.sleep(0.3)
        if is_url_healthy(target_url, timeout=1.0, ca_file=ca_file):
            lan_ip = get_local_ip()
            port = getattr(config, "BACKEND_PORT", 8000)
            scheme = "https" if target_url.lower().startswith("https://") else "http"
            print("\n" + "=" * 62)
            print(" [READY] J.A.R.V.I.S. 2.0 HUD is online!")
            print(f" Local URL:       {target_url}")
            if getattr(config, "ENABLE_LAN", False):
                print(f" LAN IP:          {scheme}://{lan_ip}:{port}")
            print(" Opening HUD in your default browser...")
            print("=" * 62 + "\n")
            try:
                webbrowser.open(target_url)
            except Exception as e:
                print(f"[WARNING] Automatic browser launch failed: {e}")
                print(f"Please open {target_url} manually in your browser.")
            return

    print(f"\n[WARNING] Backend health check timed out after {int(timeout_seconds)}s.")
    print("Browser was not opened automatically. Please check the terminal logs above.")


def main():
    host = getattr(config, "BACKEND_HOST", "127.0.0.1")
    port = getattr(config, "BACKEND_PORT", 8000)
    tls_cfg = config.get_tls_config() if hasattr(config, "get_tls_config") else {"enabled": False, "certfile": None, "keyfile": None, "behind_reverse_proxy": False}
    scheme = "https" if tls_cfg["enabled"] else "http"
    target_url = f"{scheme}://127.0.0.1:{port}/"

    print("=" * 62)
    print("                 J.A.R.V.I.S. 2.0 LAUNCHER")
    print("=" * 62)

    # 1. Pre-flight check: Is J.A.R.V.I.S. already running on port 8000?
    if is_url_healthy(target_url, timeout=1.0, ca_file=tls_cfg["certfile"]):
        print(f"\n[INFO] J.A.R.V.I.S. backend is already running on {target_url}")
        print("[INFO] Opening J.A.R.V.I.S. HUD in default browser...")
        try:
            webbrowser.open(target_url)
        except Exception:
            pass
        print("\n" + "=" * 62)
        print(" [ONLINE] J.A.R.V.I.S. is already active and serving requests.")
        print(f" URL: {target_url}")
        print("=" * 62)
        try:
            choice = input("\nPress ENTER to close this window, or type 'R' and press ENTER to restart: ").strip().lower()
            if choice == "r":
                print("\n[RESTART] Stopping existing instance...")
                free_port_if_stale(port)
                time.sleep(1.0)
            else:
                return
        except (KeyboardInterrupt, EOFError, OSError):
            return

    elif is_port_in_use(port, host=host):
        # Port in use but not healthy (stale/hung process)
        print(f"\n[WARNING] Port {port} is occupied by an unresponsive process.")
        free_port_if_stale(port)

    # 2. Ollama pre-flight check & auto-start
    print("\n[1/3] Checking Ollama LLM server...")
    ensure_ollama_running(timeout_seconds=25.0)

    # 3. Start automated browser launch monitor thread
    print("\n[2/3] Setting up automatic frontend browser launcher...")
    opener_thread = threading.Thread(
        target=_browser_launch_worker,
        args=(target_url, 60.0, tls_cfg["certfile"]),
        daemon=True,
        name="jarvis-browser-launcher"
    )
    opener_thread.start()

    # 4. Start FastAPI / Uvicorn server in foreground
    print(f"\n[3/3] Starting J.A.R.V.I.S. backend on {host}:{port} ({scheme.upper()}) ...")
    print(f"      Listening on: {target_url} (local)")
    if getattr(config, "ENABLE_LAN", False):
        print(f"      LAN Access:   {scheme}://{get_local_ip()}:{port}")
    if tls_cfg.get("behind_reverse_proxy"):
        print("      Proxy Mode:   JARVIS_BEHIND_REVERSE_PROXY=true (direct loopback trust disabled)")
    print("      Logs and tracebacks will appear below in real-time.")
    print("      Press CTRL+C at any time to gracefully stop J.A.R.V.I.S.\n")

    import uvicorn
    uvicorn_kwargs = {
        "host": host,
        "port": port,
        "reload": False,
        "log_level": "info",
    }
    if tls_cfg["enabled"]:
        uvicorn_kwargs["ssl_certfile"] = tls_cfg["certfile"]
        uvicorn_kwargs["ssl_keyfile"] = tls_cfg["keyfile"]

    try:
        uvicorn.run("app.main:app", **uvicorn_kwargs)
    except OSError as e:
        print("\n" + "=" * 62)
        print(f" [ERROR] Could not bind to port {port}: {e}")
        print(" Attempting to clear port and retry...")
        print("=" * 62 + "\n")
        if free_port_if_stale(port):
            try:
                uvicorn.run("app.main:app", **uvicorn_kwargs)
            except Exception as retry_err:
                print(f"[FATAL] Retry failed: {retry_err}")
                sys.exit(1)
        else:
            sys.exit(1)
    except KeyboardInterrupt:
        print("\n[SHUTDOWN] J.A.R.V.I.S. stopped by user.")


if __name__ == "__main__":
    main()

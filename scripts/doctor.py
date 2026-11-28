#!/usr/bin/env python3
"""
scripts/doctor.py - System Health and Diagnostic Utility for J.A.R.V.I.S.

Verifies:
  1. Python version & virtual environment
  2. Installed dependencies (fastapi, uvicorn, ollama, faster_whisper, etc.)
  3. .env presence, API_KEY set (boolean only, never printed), no LIVEKIT_* leftovers
  4. Disk space on current drive (> 2 GB)
  5. SQLite DB readability & PRAGMA integrity_check
  6. Frontend HUD static files presence
  7. Piper TTS model presence
  8. Whisper STT device resolution (CUDA or CPU)
  9. Ollama service connectivity (port 11434)
 10. Required Ollama model presence (qwen3.5:4b)
 11. Model inference sanity check
 12. Token bootstrap security check
 13. WebSocket communication round trip

Usage:
  python scripts/doctor.py
"""

import sys
import os
import shutil
import sqlite3
import urllib.request
import json
import time

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


class Colors:
    GREEN = "\033[92m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    BOLD = "\033[1m"
    RESET = "\033[0m"


def print_check(name: str, status: str, detail: str = "", fix: str = ""):
    badge = ""
    if status == "PASS":
        badge = f"{Colors.GREEN}[PASS]{Colors.RESET}"
    elif status == "FAIL":
        badge = f"{Colors.RED}[FAIL]{Colors.RESET}"
    elif status == "WARN":
        badge = f"{Colors.YELLOW}[WARN]{Colors.RESET}"
    else:
        badge = f"[{status}]"

    print(f"{badge} {Colors.BOLD}{name:<32}{Colors.RESET} {detail}")
    if fix and status in ("FAIL", "WARN"):
        print(f"       -> Fix: {fix}")


def check_python_and_venv() -> bool:
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info < (3, 10):
        print_check("Python Environment", "FAIL", f"Python {py_ver} (must be >= 3.10)", "Install Python 3.10+")
        return False
    if not in_venv:
        print_check("Python Environment", "WARN", f"Python {py_ver} (Not running in a virtualenv)", "Activate venv: .\\venv\\Scripts\\activate")
        return True
    print_check("Python Environment", "PASS", f"Python {py_ver} in venv: {os.path.basename(sys.prefix)}")
    return True


def check_core_dependencies() -> bool:
    required_pkgs = [
        ("fastapi", "fastapi"),
        ("uvicorn", "uvicorn"),
        ("ollama", "ollama"),
        ("pydantic", "pydantic"),
        ("ctranslate2", "ctranslate2"),
        ("faster_whisper", "faster-whisper"),
        ("websockets", "websockets"),
        ("httpx", "httpx"),
    ]
    missing = []
    for mod_name, pkg_name in required_pkgs:
        try:
            __import__(mod_name)
        except ImportError:
            missing.append(pkg_name)

    if missing:
        print_check("Core Dependencies", "FAIL", f"Missing: {', '.join(missing)}", "Run: pip install -r requirements.txt")
        return False
    print_check("Core Dependencies", "PASS", f"All {len(required_pkgs)} critical packages importable")
    return True


def check_env_hygiene() -> bool:
    env_path = os.path.join(PROJECT_ROOT, ".env")
    if not os.path.exists(env_path):
        print_check("Environment (.env)", "FAIL", ".env file not found", "Copy .env.example to .env and configure it")
        return False

    with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()

    has_api_key = False
    has_enable_lan = False
    livekit_keys = []

    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if key in ("API_KEY", "JARVIS_API_KEY") and len(val) > 0:
                has_api_key = True
            elif key in ("ENABLE_LAN", "JARVIS_ENABLE_LAN"):
                has_enable_lan = True
            elif key.startswith("LIVEKIT_"):
                livekit_keys.append(key)

    if not has_api_key:
        import config
        if getattr(config, "API_KEY", ""):
            has_api_key = True

    if livekit_keys:
        print_check("Environment (.env)", "FAIL", f"Found deprecated LiveKit keys: {', '.join(livekit_keys)}", "Remove LIVEKIT_* keys from .env")
        return False

    if not has_api_key:
        print_check("Environment (.env)", "FAIL", "API_KEY is unset or empty", "Set a secure random API_KEY in .env")
        return False

    detail = f"Configured (API_KEY=SET, ENABLE_LAN={'SET' if has_enable_lan else 'DEFAULT'}, No LiveKit keys)"
    print_check("Environment (.env)", "PASS", detail)
    return True


def check_disk_space() -> bool:
    try:
        usage = shutil.disk_usage(PROJECT_ROOT)
        free_gb = usage.free / (1024 ** 3)
        if free_gb < 2.0:
            print_check("Disk Space", "WARN", f"{free_gb:.1f} GB free (< 2 GB recommended)", "Free disk space on host drive")
            return True
        print_check("Disk Space", "PASS", f"{free_gb:.1f} GB free")
        return True
    except Exception as e:
        print_check("Disk Space", "WARN", f"Could not check disk space: {e}")
        return True


def check_database_integrity() -> bool:
    db_path = os.path.join(PROJECT_ROOT, "jarvis_memory.db")
    if not os.path.exists(db_path):
        print_check("Database Integrity", "WARN", "jarvis_memory.db not found (will be created on first start)")
        return True

    try:
        with sqlite3.connect(db_path, timeout=3.0) as conn:
            cursor = conn.execute("PRAGMA integrity_check;")
            rows = cursor.fetchall()
            if rows and rows[0][0] == "ok":
                cur_mem = conn.execute("SELECT count(*) FROM unified_memories;")
                mem_count = cur_mem.fetchone()[0]
                print_check("Database Integrity", "PASS", f"PRAGMA integrity_check OK ({mem_count} memories indexed)")
                return True
            else:
                print_check("Database Integrity", "FAIL", f"Integrity check failed: {rows}", "Run scripts/backup_db.py or repair SQLite database")
                return False
    except Exception as e:
        print_check("Database Integrity", "FAIL", f"Database query error: {e}", "Ensure SQLite database file is not locked or corrupt")
        return False


def check_frontend_files() -> bool:
    frontend_dir = os.path.join(PROJECT_ROOT, "frontend")
    required_files = ["index.html", "style.css", "app.js"]
    missing = [f for f in required_files if not os.path.isfile(os.path.join(frontend_dir, f))]
    if missing:
        print_check("HUD Frontend Files", "FAIL", f"Missing files in frontend/: {', '.join(missing)}", "Restore missing files from git")
        return False
    print_check("HUD Frontend Files", "PASS", "index.html, style.css, app.js present")
    return True


def check_piper_tts() -> bool:
    model_path = os.path.join(PROJECT_ROOT, "models", "en_GB-alan-medium.onnx")
    if not os.path.exists(model_path):
        print_check("Piper TTS Model", "FAIL", f"Model not found at models/en_GB-alan-medium.onnx", "Download Piper ONNX voice model into models/")
        return False
    size_mb = os.path.getsize(model_path) / (1024 * 1024)
    print_check("Piper TTS Model", "PASS", f"en_GB-alan-medium.onnx present ({size_mb:.1f} MB)")
    return True


def check_whisper_stt() -> bool:
    try:
        from app.voice.local_voice_service import resolve_stt_device, check_cuda_runtime_loadable
        device, compute_type = resolve_stt_device()
        extra_info = ""
        if device == "cpu":
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0 and not check_cuda_runtime_loadable():
                    extra_info = " (cuBLAS DLL missing; clean CPU fallback active)"
            except Exception:
                pass
        print_check("Whisper STT Device", "PASS", f"Resolved device={device}, compute_type={compute_type}{extra_info}")
        return True
    except Exception as e:
        print_check("Whisper STT Device", "WARN", f"Resolution fallback: {e}", "Check ctranslate2 / CUDA installation")
        return True


def check_ollama_service() -> tuple[bool, list[str]]:
    url = "http://127.0.0.1:11434/api/tags"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-Doctor/1.0"})
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                models = [m.get("name", "") for m in data.get("models", [])]
                print_check("Ollama Service", "PASS", f"Reachable at 127.0.0.1:11434 ({len(models)} models)")
                return True, models
            else:
                print_check("Ollama Service", "FAIL", f"HTTP {resp.status}", "Check Ollama daemon status")
                return False, []
    except Exception as e:
        print_check("Ollama Service", "FAIL", f"Unreachable: {e}", "Start Ollama daemon (ollama serve)")
        return False, []


def check_ollama_model(models: list[str], required_model: str = "qwen3.5:4b") -> bool:
    matched = any(required_model in m for m in models)
    if not matched:
        print_check("Required Model", "FAIL", f"'{required_model}' not found in Ollama", f"Run: ollama pull {required_model}")
        return False
    print_check("Required Model", "PASS", f"'{required_model}' installed")
    return True


def check_model_inference(required_model: str = "qwen3.5:4b") -> bool:
    url = "http://127.0.0.1:11434/api/generate"
    payload = json.dumps({"model": required_model, "prompt": "Hi", "stream": False}).encode("utf-8")
    try:
        t0 = time.perf_counter()
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            elapsed = time.perf_counter() - t0
            if resp.status == 200:
                print_check("Model Inference", "PASS", f"Responded in {elapsed:.2f}s")
                return True
            else:
                print_check("Model Inference", "FAIL", f"HTTP {resp.status}", "Check Ollama logs")
                return False
    except Exception as e:
        print_check("Model Inference", "WARN", f"Inference check timed out or failed: {e}", "Ensure model fits in available memory")
        return True


def check_token_bootstrap_and_websocket() -> bool:
    try:
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app, client=("127.0.0.1", 50000))
        res = client.get(
            "/api/auth/token",
            headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
        )
        if res.status_code != 200:
            print_check("Token Bootstrap", "FAIL", f"HTTP {res.status_code}: {res.text}", "Check /api/auth/token implementation")
            return False
        token = res.json().get("token")
        if not token:
            print_check("Token Bootstrap", "FAIL", "No token returned", "Check API_KEY configuration")
            return False
        print_check("Token Bootstrap", "PASS", "Bootstrap token issued successfully over loopback")

        # Test WebSocket connectivity with auth handshake
        with client.websocket_connect(
            "/ws/conversation",
            headers={"Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}
        ) as ws:
            # Server sends initial greeting frame on connect
            init_frame = ws.receive_json()
            ws.send_json({"type": "auth", "token": token})
            frame = ws.receive_json()
            if frame.get("type") != "auth_success":
                print_check("WebSocket Connection", "FAIL", f"Unexpected frame: {frame}", "Check WS auth handler")
                return False
            print_check("WebSocket Connection", "PASS", "Connected and authenticated via /ws/conversation")
            return True
    except Exception as e:
        print_check("Token & WebSocket", "FAIL", f"TestClient check failed: {e}", "Verify FastAPI route wiring")
        return False


def main():
    print(f"\n{Colors.BOLD}{Colors.BLUE}======================================================{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BLUE}            J.A.R.V.I.S. System Doctor                {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BLUE}======================================================{Colors.RESET}\n")

    results = []
    results.append(check_python_and_venv())
    results.append(check_core_dependencies())
    results.append(check_env_hygiene())
    results.append(check_disk_space())
    results.append(check_database_integrity())
    results.append(check_frontend_files())
    results.append(check_piper_tts())
    results.append(check_whisper_stt())

    ollama_ok, models = check_ollama_service()
    results.append(ollama_ok)
    if ollama_ok:
        results.append(check_ollama_model(models))
        results.append(check_model_inference())
    else:
        results.append(False)

    results.append(check_token_bootstrap_and_websocket())

    print(f"\n{Colors.BOLD}{Colors.BLUE}======================================================{Colors.RESET}")
    if all(results):
        print(f"{Colors.BOLD}{Colors.GREEN}   ALL CHECKS PASSED - SYSTEM IS READY FOR RELEASE    {Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.BLUE}======================================================{Colors.RESET}\n")
        sys.exit(0)
    else:
        print(f"{Colors.BOLD}{Colors.RED}   SOME CHECKS FAILED - REVIEW FIXES ABOVE            {Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.BLUE}======================================================{Colors.RESET}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()

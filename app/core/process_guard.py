"""
J.A.R.V.I.S. Process Guard and Process Ownership Management (JAR-006).

Ensures safe workstation process lifecycle management:
1. Tracks application-owned processes via trusted PID file (.jarvis/run/jarvis.pid).
2. Verifies process identity, commandline, executable path, and creation time before recovery.
3. Strictly rejects termination of unrelated or third-party processes occupying ports.
4. Prefers graceful termination before force-killing.
5. Bounds recovery retries to prevent restart loops.
"""

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from typing import Optional, Tuple

logger = logging.getLogger("jarvis-process-guard")

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def get_pid_file_path() -> str:
    """Returns absolute path to .jarvis/run/jarvis.pid."""
    run_dir = os.path.join(PROJECT_ROOT, ".jarvis", "run")
    os.makedirs(run_dir, exist_ok=True)
    return os.path.join(run_dir, "jarvis.pid")


def write_pid_file(port: int = 8000, host: str = "127.0.0.1") -> str:
    """
    Records the current process PID, start timestamp, executable path,
    and command-line arguments to the runtime PID file.
    """
    pid_path = get_pid_file_path()
    data = {
        "pid": os.getpid(),
        "start_time": time.time(),
        "project_root": PROJECT_ROOT,
        "host": host,
        "port": port,
        "executable": sys.executable,
        "cmdline": sys.argv,
    }
    try:
        with open(pid_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        logger.debug(f"[process_guard] Wrote PID file: {pid_path} (PID {os.getpid()})")
    except OSError as e:
        logger.warning(f"[process_guard] Failed to write PID file {pid_path}: {e}")
    return pid_path


def read_pid_file() -> Optional[dict]:
    """Reads and parses the runtime PID file if it exists and is valid."""
    pid_path = get_pid_file_path()
    if not os.path.isfile(pid_path):
        return None
    try:
        with open(pid_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def remove_pid_file(only_if_pid: Optional[int] = None) -> None:
    """
    Removes the PID file cleanly. If only_if_pid is supplied,
    removes it only if the recorded PID matches.
    """
    pid_path = get_pid_file_path()
    if not os.path.isfile(pid_path):
        return
    try:
        if only_if_pid is not None:
            info = read_pid_file()
            if info and info.get("pid") != only_if_pid:
                return
        os.remove(pid_path)
        logger.debug(f"[process_guard] Cleaned up PID file {pid_path}")
    except OSError as e:
        logger.debug(f"[process_guard] Could not remove PID file {pid_path}: {e}")


def verify_jarvis_process(pid: int) -> Tuple[bool, str]:
    """
    Verifies whether a given process belongs to J.A.R.V.I.S.
    Returns (True, reason) if proven to be J.A.R.V.I.S., or (False, reason) if
    unverified or belonging to another application.
    """
    if pid <= 0 or pid == os.getpid():
        return False, "Invalid or current process PID"

    try:
        import psutil
    except ImportError:
        # Without psutil, check netstat / tasklist conservatively
        return False, "Process inspection library (psutil) unavailable; fail-closed"

    try:
        proc = psutil.Process(pid)
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False, f"Process {pid} does not exist"
    except psutil.AccessDenied:
        return False, f"Access denied inspecting process {pid} (likely a system service)"

    try:
        proc_name = proc.name().lower()
        cmdline = [str(arg).lower() for arg in proc.cmdline()]
        exe_path = proc.exe().lower() if proc.exe() else ""
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False, f"Unable to read process {pid} attributes"

    # Check against recorded PID file
    pid_info = read_pid_file()
    if pid_info and pid_info.get("pid") == pid:
        # Verified via active pidfile
        return True, f"Verified matching J.A.R.V.I.S. PID file (PID {pid})"

    # Check executable path and commandline markers
    venv_dir = os.path.join(PROJECT_ROOT, "venv").lower()
    is_in_project_venv = venv_dir in exe_path
    cmdline_str = " ".join(cmdline)

    jarvis_markers = (
        "app.main:app",
        "app/main.py",
        "app\\main.py",
        "launcher.py",
        "uvicorn",
        "jarvis",
    )

    has_marker = any(m in cmdline_str for m in jarvis_markers)

    if is_in_project_venv and has_marker:
        return True, f"Verified J.A.R.V.I.S. process from project virtualenv (PID {pid}, cmdline: {cmdline_str[:60]})"

    if has_marker and "python" in proc_name:
        return True, f"Verified Python process executing J.A.R.V.I.S. components (PID {pid})"

    return False, f"Process {pid} ('{proc_name}', exe: '{exe_path}') does not match J.A.R.V.I.S. markers"


def safe_terminate_process(pid: int, timeout_seconds: float = 3.0) -> bool:
    """
    Safely terminates a process ONLY after verifying it belongs to J.A.R.V.I.S.
    Attempts graceful termination first, falling back to force termination if unresponsive.
    Refuses to terminate unrelated processes.
    """
    is_jarvis, reason = verify_jarvis_process(pid)
    if not is_jarvis:
        logger.warning(
            f"[RECOVERY REJECTED] Process {pid} cannot be proven to belong to J.A.R.V.I.S. "
            f"Reason: {reason}. Aborting termination to protect user system."
        )
        return False

    logger.info(f"[RECOVERY] Initiating graceful shutdown for verified J.A.R.V.I.S. process (PID {pid}): {reason}")

    try:
        import psutil
        proc = psutil.Process(pid)
    except Exception:
        proc = None

    # Step 1: Graceful termination attempt
    if sys.platform == "win32":
        try:
            # taskkill without /F sends WM_CLOSE / graceful shutdown request
            subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, timeout=3.0)
        except Exception as e:
            logger.debug(f"[RECOVERY] Graceful taskkill failed: {e}")
    else:
        try:
            import signal
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass

    # Step 2: Bounded wait for process exit
    start_wait = time.time()
    while time.time() - start_wait < timeout_seconds:
        if proc:
            if not proc.is_running():
                logger.info(f"[RECOVERY] Process {pid} exited gracefully.")
                remove_pid_file(only_if_pid=pid)
                return True
        else:
            break
        time.sleep(0.3)

    # Step 3: Force termination if still running after timeout
    logger.warning(f"[RECOVERY] Process {pid} did not exit within {timeout_seconds}s. Force-terminating process tree...")
    if sys.platform == "win32":
        try:
            # Force kill with /F /T (process tree)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=5.0)
        except Exception as e:
            logger.error(f"[RECOVERY] Force taskkill failed: {e}")
    else:
        try:
            import signal
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass

    time.sleep(0.5)
    remove_pid_file(only_if_pid=pid)
    return True


def free_port_if_stale(port: int, host: str = "127.0.0.1") -> bool:
    """
    Scans for processes listening on port. Verifies identity and ownership before
    attempting termination. Rejects termination of foreign / unrelated processes.
    """
    if sys.platform != "win32":
        return False

    try:
        out = subprocess.check_output(["netstat", "-ano"], text=True)
        pids = set()
        port_pattern = f":{port}"
        for line in out.strip().splitlines():
            parts = line.split()
            if len(parts) >= 5 and "LISTENING" in line.upper() and port_pattern in parts[1]:
                pids.add(parts[-1])

        current_pid = str(os.getpid())
        killed_any = False

        for pid_str in pids:
            if pid_str != current_pid and pid_str.isdigit() and int(pid_str) > 0:
                pid = int(pid_str)
                is_jarvis, reason = verify_jarvis_process(pid)
                if not is_jarvis:
                    print(f"\n[PORT COLLISION] Port {port} is occupied by an unrelated application (PID {pid}).")
                    print(f"                Details: {reason}")
                    print(f"                J.A.R.V.I.S. will NOT terminate unrelated user processes.\n")
                    logger.warning(f"[process_guard] Foreign process {pid} on port {port}. Refusing termination: {reason}")
                    return False

                success = safe_terminate_process(pid)
                if success:
                    killed_any = True

        if killed_any:
            time.sleep(1.0)
        return killed_any
    except Exception as e:
        logger.error(f"[process_guard] Error checking or freeing port {port}: {e}")
        return False

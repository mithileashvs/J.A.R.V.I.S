"""
app/voice/agent_process.py - Voice process and readiness lifecycle management.
"""

import os
import sys
import time
import asyncio
import threading
import logging

logger = logging.getLogger("jarvis-voice-agent")
from datetime import datetime, timezone
from typing import Optional

try:
    from app.memory import log_event
except ImportError:
    from memory import log_event

agent_process: Optional[subprocess.Popen] = None
agent_status: dict = {
    "running":    False,
    "pid":        None,
    "started_at": None,
    "restarts":   0,
}

VOICE_STAGE_NOT_STARTED = "not_started"
VOICE_STAGE_STARTING = "starting"
VOICE_STAGE_MODELS_LOADING = "models_loading"
VOICE_STAGE_MODELS_READY = "models_ready"
VOICE_STAGE_READY = "ready"
VOICE_STAGE_FAILED = "failed"
_VOICE_PENDING_STAGES = (VOICE_STAGE_STARTING, VOICE_STAGE_MODELS_LOADING, VOICE_STAGE_MODELS_READY)

voice_status: dict = {
    "stage":      VOICE_STAGE_NOT_STARTED,
    "detail":     None,
    "updated_at": None,
}
_voice_ready_event = threading.Event()


def _set_voice_stage(stage: str, detail: Optional[str] = None) -> None:
    try:
        stage_str = str(stage) if stage is not None else VOICE_STAGE_FAILED
        voice_status["stage"] = stage_str
        voice_status["detail"] = str(detail) if detail is not None else None
        voice_status["updated_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        if stage_str == VOICE_STAGE_READY:
            _voice_ready_event.set()
        else:
            _voice_ready_event.clear()
        print(f"[JARVIS] Voice pipeline stage: {stage_str}" + (f" ({detail})" if detail else ""))
    except Exception as e:
        print(f"[JARVIS] Error setting voice stage: {e}")


def voice_is_ready() -> bool:
    return voice_status["stage"] == VOICE_STAGE_READY


async def wait_for_voice_ready(timeout: float = 45.0) -> bool:
    if voice_is_ready():
        return True
    if voice_status["stage"] not in _VOICE_PENDING_STAGES:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _voice_ready_event.is_set():
            return True
        if voice_status["stage"] == "failed":
            return False
        await asyncio.sleep(0.25)
    return voice_is_ready()


def _find_workspace_root() -> str:
    cur = os.path.dirname(os.path.abspath(__file__))
    while cur and cur != os.path.dirname(cur):
        if os.path.isfile(os.path.join(cur, "startup.bat")) or os.path.isfile(os.path.join(cur, ".env")):
            return cur
        cur = os.path.dirname(cur)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def start_agent():
    global agent_process

    # Local in-process voice service (replaces LiveKit subprocess)
    try:
        from app.voice.local_voice_service import LocalVoiceService
        voice_svc = LocalVoiceService.get_instance()

        if voice_svc.is_ready:
            print("[JARVIS] Local voice pipeline is already initialized and ready.")
            _set_voice_stage(VOICE_STAGE_READY, "local faster-whisper and piper ready")
            agent_status["running"] = True
            agent_status["pid"] = os.getpid()
            return

        _set_voice_stage(VOICE_STAGE_MODELS_LOADING, "preloading faster-whisper and piper")
        agent_status["running"] = True
        agent_status["pid"] = os.getpid()
        agent_status["started_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        agent_status["restarts"] += 1

        def _init_bg():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                ok = loop.run_until_complete(voice_svc.initialize())
                if ok:
                    _set_voice_stage(VOICE_STAGE_READY, "local faster-whisper and piper ready")
                    print("[JARVIS] Local voice pipeline ready (faster-whisper + piper).")
                    try:
                        log_event("agent_start", f"Local voice service ready with PID {os.getpid()}")
                    except Exception:
                        pass
                    # Background warm-up without delaying readiness (readiness is already broadcast/set above)
                    try:
                        loop.run_until_complete(voice_svc.warm_up())
                    except Exception as w_err:
                        logger.warning(f"[LOCAL-VOICE] Warm-up warning: {w_err}")
                else:
                    err_msg = getattr(voice_svc, "_load_error", None) or "failed to load voice models"
                    _set_voice_stage(VOICE_STAGE_FAILED, str(err_msg))
                    try:
                        log_event("error", f"Local voice initialization failed: {err_msg}")
                    except Exception:
                        pass
            except Exception as e:
                try:
                    _set_voice_stage(VOICE_STAGE_FAILED, str(e))
                except Exception:
                    pass
                try:
                    log_event("error", f"Local voice thread error: {e}")
                except Exception:
                    pass
            finally:
                loop.close()

        threading.Thread(target=_init_bg, daemon=True, name="voice-preload-bg").start()

    except Exception as e:
        try:
            log_event("error", f"Failed to start voice service: {str(e)}")
        except Exception:
            pass
        print(f"[JARVIS] Failed to start voice service: {e}")


def stop_agent():
    global agent_process
    try:
        from app.voice.local_voice_service import LocalVoiceService
        LocalVoiceService.get_instance().cancel_current_turn()
    except Exception:
        pass

    if agent_process and agent_process.poll() is None:
        agent_process.terminate()
        try:
            agent_process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            agent_process.kill()

    agent_status["running"] = False
    agent_status["pid"]     = None
    _set_voice_stage(VOICE_STAGE_NOT_STARTED, "agent stopped")

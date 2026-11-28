"""
app/api/voice_rest.py - Voice REST Endpoints and Agent Lifecycle Controls.
"""

import os
import sys
import time
import base64
import asyncio
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

try:
    from app.memory import save_message, log_event
except ImportError:
    from memory import save_message, log_event

from app.automation import proactive_engine
from app.ws.manager import manager
import app.voice.agent_process as agent_process_mod
from app.voice.agent_process import (
    agent_status,
    voice_status,
    _set_voice_stage,
    voice_is_ready,
    start_agent,
    stop_agent,
)

def _log_event(event_type: str, message: str = ""):
    main_mod = sys.modules.get("main") or sys.modules.get("app.main")
    fn = getattr(main_mod, "log_event", log_event) if main_mod else log_event
    return fn(event_type, message)

router = APIRouter(tags=["voice"])


class TranscriptRequest(BaseModel):
    role:       str
    content:    str
    session_id: Optional[str] = "voice-session"


class AgentStateRequest(BaseModel):
    state: str


class VoiceReadyRequest(BaseModel):
    stage: str
    detail: Optional[str] = None


class VoiceCorrectionRequest(BaseModel):
    original: str
    corrected: str


@router.post("/voice/transcript")
async def voice_transcript(request: TranscriptRequest):
    """Receives voice transcripts from agent and broadcasts to UI."""
    session_id = "voice-session"

    proactive_engine.proactive_engine.note_user_activity(quiet_seconds=25.0)

    save_message(session_id, request.role, request.content)

    await manager.broadcast({
        "type":       "message",
        "role":       request.role,
        "content":    request.content,
        "session_id": session_id,
        "timestamp":  datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
    })

    log_event(
        "voice_transcript",
        f"{request.role}: {request.content[:50]}..."
    )


@router.post("/voice/state")
async def voice_state(request: AgentStateRequest):
    """Receives real agent processing state ("listening"/"thinking"/"speaking") and broadcasts it."""
    await manager.broadcast({
        "type":  "voice_state",
        "state": request.state,
    })
    return {"status": "ok"}


@router.post("/voice/ready")
async def voice_ready(request: VoiceReadyRequest):
    """Startup-stage reports from agent."""
    stage = (request.stage or "").strip().lower()
    allowed = {"models_loading", "models_ready", "failed"}
    if stage not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown voice stage '{request.stage}' (expected one of {sorted(allowed)})",
        )
    _set_voice_stage(stage, request.detail)
    await manager.broadcast({
        "type":  "voice_stage",
        "stage": stage,
        "detail": request.detail,
        "ready": voice_is_ready(),
    })
    return {"status": "ok", "stage": stage, "ready": voice_is_ready()}


@router.get("/voice/ready")
async def voice_ready_status():
    return {
        "stage":      voice_status["stage"],
        "detail":     voice_status["detail"],
        "ready":      voice_is_ready(),
        "updated_at": voice_status["updated_at"],
    }


@router.post("/agent/restart")
async def restart_agent():
    stop_agent()
    await asyncio.sleep(1)
    start_agent()
    log_event("agent_restart", "Agent manually restarted via API")
    return {
        "status":  "restarted",
        "pid":     agent_status["pid"],
        "message": "Agent restarted."
    }


@router.post("/agent/stop")
async def stop_agent_endpoint():
    stop_agent()
    return {"status": "stopped", "message": "Agent stopped."}


@router.post("/agent/start")
async def start_agent_endpoint():
    proc = agent_process_mod.agent_process
    status = agent_process_mod.agent_status
    start_fn = agent_process_mod.start_agent

    agent_alive = proc is not None and proc.poll() is None
    status["running"] = agent_alive
    if agent_alive:
        return {"status": "already_running", "pid": status.get("pid")}
    start_fn()
    return {
        "status":  "started",
        "pid":     status.get("pid"),
        "message": "Agent started."
    }


@router.post("/api/voice/transcribe")
async def api_voice_transcribe(request: Request):
    """
    Local speech recognition endpoint powered by faster-whisper.
    Accepts raw audio bytes or JSON with base64 audio.
    """
    from app.voice.local_voice_service import LocalVoiceService
    v_svc = LocalVoiceService.get_instance()

    content_type = request.headers.get("content-type", "")
    format_hint = "wav"
    if "application/json" in content_type:
        try:
            data = await request.json()
            raw_b64 = data.get("audio", "")
            format_hint = data.get("format", "wav")
            audio_bytes = base64.b64decode(raw_b64)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid JSON/audio payload: {e}")
    else:
        audio_bytes = await request.body()

    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio payload")

    MAX_AUDIO_BYTES = 15 * 1024 * 1024  # 15 MB limit
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Audio payload too large ({len(audio_bytes):,} bytes). Maximum size is 15 MB.",
        )

    t0 = time.time()
    try:
        from app.core.concurrency import VoiceProcessingGuard
        voice_guard = VoiceProcessingGuard(timeout=15.0)
    except Exception:
        voice_guard = None

    try:
        if voice_guard:
            with voice_guard:
                text = await v_svc.transcribe(audio_bytes, format_hint=format_hint)
        else:
            text = await v_svc.transcribe(audio_bytes, format_hint=format_hint)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Voice transcription service unavailable: {e}")
    dur = time.time() - t0

    return {
        "text": text,
        "duration_seconds": round(dur, 3),
        "engine": "faster-whisper",
        "model": v_svc.whisper_model_size,
    }


@router.post("/api/voice/synthesize")
async def api_voice_synthesize(request: Request):
    """
    Local speech synthesis endpoint powered by Piper TTS.
    Accepts JSON {"text": "Hello"}. Returns sentence chunks with base64 WAV.
    """
    from app.voice.local_voice_service import LocalVoiceService
    v_svc = LocalVoiceService.get_instance()

    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    text = (data.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Missing 'text' field")

    MAX_SYNTH_CHARS = 2000
    if len(text) > MAX_SYNTH_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"Text length exceeds maximum limit of {MAX_SYNTH_CHARS:,} characters.",
        )

    t0 = time.time()
    try:
        from app.core.concurrency import VoiceProcessingGuard
        voice_guard = VoiceProcessingGuard(timeout=15.0)
    except Exception:
        voice_guard = None

    try:
        if voice_guard:
            with voice_guard:
                chunks = await v_svc.synthesize(text)
        else:
            chunks = await v_svc.synthesize(text)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Voice synthesis service unavailable: {e}")
    dur = time.time() - t0

    encoded_chunks = [
        {"sentence": s, "audio": v_svc.wav_to_base64(w)}
        for s, w in chunks
    ]

    return {
        "text": text,
        "chunks": encoded_chunks,
        "sample_rate": 22050,
        "duration_seconds": round(dur, 3),
        "engine": "piper",
        "model": os.path.basename(v_svc.piper_model_path),
    }


@router.get("/api/voice/corrections")
async def get_corrections_endpoint():
    from app.voice.voice_vocabulary import get_voice_corrections
    return {"corrections": get_voice_corrections()}


@router.post("/api/voice/corrections")
async def post_corrections_endpoint(req: VoiceCorrectionRequest):
    from app.voice.voice_vocabulary import record_voice_correction
    record_voice_correction(req.original, req.corrected)
    return {"status": "ok", "original": req.original, "corrected": req.corrected}


@router.get("/api/voice/diagnostics")
async def get_voice_diagnostics_endpoint(limit: int = 50):
    from app.voice.voice_diagnostics import get_voice_diagnostic_logger
    diag = get_voice_diagnostic_logger()
    events = diag.get_recent(limit=limit)
    return {"events": events, "count": len(events)}

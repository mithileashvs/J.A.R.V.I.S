"""
app/voice/voice_debug.py - Opt-In Diagnostic Capture for Voice Turns.

Activated when JARVIS_VOICE_DEBUG_CAPTURE=1 (default OFF).
Captures incoming raw audio blobs and rich metadata sidecars under .jarvis/voice_debug/.
Enforces automatic FIFO retention (keeps at most the latest 50 clips).
All disk writes are asynchronous to guarantee < 5ms latency overhead.
"""

import os
import io
import json
import time
import logging
import asyncio
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional, Dict, Any

logger = logging.getLogger("jarvis-voice-debug")

MAX_DEBUG_CLIPS = 50
DEBUG_DIR = Path(".jarvis/voice_debug")


def is_voice_debug_enabled() -> bool:
    """Check if voice debug capture is opted into via environment variable."""
    return os.getenv("JARVIS_VOICE_DEBUG_CAPTURE", "0").lower().strip() in ("1", "true", "yes")


def _prune_old_clips(debug_dir: Path, max_clips: int = MAX_DEBUG_CLIPS) -> None:
    """Retain only the latest max_clips audio files and their JSON sidecars."""
    try:
        if not debug_dir.exists():
            return
        audio_extensions = {".webm", ".wav", ".ogg", ".mp4", ".pcm"}
        audio_files = [
            f for f in debug_dir.iterdir()
            if f.is_file() and f.suffix.lower() in audio_extensions
        ]
        # Sort by modification time ascending (oldest first)
        audio_files.sort(key=lambda p: p.stat().st_mtime)

        excess_count = len(audio_files) - max_clips
        if excess_count > 0:
            for old_audio in audio_files[:excess_count]:
                stem = old_audio.stem
                json_file = old_audio.with_suffix(".json")
                try:
                    old_audio.unlink(missing_ok=True)
                except Exception as del_err:
                    logger.debug(f"Failed deleting old debug audio {old_audio}: {del_err}")
                try:
                    if json_file.exists():
                        json_file.unlink(missing_ok=True)
                except Exception as del_err:
                    logger.debug(f"Failed deleting old debug json {json_file}: {del_err}")
    except Exception as e:
        logger.warning(f"[VOICE-DEBUG] Pruning old clips failed: {e}")


class VoiceDebugSession:
    """Manages debug capture lifecycle for a single voice turn."""

    def __init__(
        self,
        turn_id: str,
        session_id: str,
        audio_bytes: bytes,
        format_hint: str = "webm",
        mime_type: Optional[str] = None,
    ):
        self.turn_id = str(turn_id)
        self.session_id = str(session_id)
        self.audio_bytes = audio_bytes
        self.format_hint = (format_hint or "webm").lower().lstrip(".")
        self.mime_type = mime_type or f"audio/{self.format_hint}"
        self.t_start = time.perf_counter()

        now_utc = datetime.now(timezone.utc)
        self.timestamp_iso = now_utc.isoformat()
        ts_slug = now_utc.strftime("%Y%m%d_%H%M%S_%f")

        self.audio_filename = f"clip_{ts_slug}_{self.turn_id}.{self.format_hint}"
        self.json_filename = f"clip_{ts_slug}_{self.turn_id}.json"

        self.metadata: Dict[str, Any] = {
            "turn_id": self.turn_id,
            "session_id": self.session_id,
            "timestamp": self.timestamp_iso,
            "audio_filename": self.audio_filename,
            "mime_type": self.mime_type,
            "format": self.format_hint,
            "size_bytes": len(audio_bytes),
            "sample_rate": 48000 if self.format_hint == "webm" else 16000,
            "duration_s": round(len(audio_bytes) / 32000.0, 3) if self.format_hint in ("pcm", "raw") else None,
            "raw_transcript": "",
            "processed_transcript": "",
            "intent": "",
            "filter_decisions": {
                "is_whisper_hallucination": False,
                "is_low_confidence_utterance": False,
                "looks_incomplete": False,
                "is_potentially_destructive": False,
            },
            "timings": {
                "endpoint_wait_ms": 0.0,
                "upload_ms": 0.0,
                "stt_ms": 0.0,
                "total_ms": 0.0,
            },
            "error": None,
        }

    def update_stt(
        self,
        raw_text: str,
        processed_text: str,
        confidence: Optional[float] = None,
        duration_s: Optional[float] = None,
        stt_ms: Optional[float] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        self.metadata["raw_transcript"] = raw_text
        self.metadata["processed_transcript"] = processed_text
        self.metadata["stt_confidence"] = confidence
        if duration_s is not None and duration_s > 0:
            self.metadata["duration_s"] = round(duration_s, 3)
        if stt_ms is not None:
            self.metadata["timings"]["stt_ms"] = round(stt_ms, 2)
        if provider:
            self.metadata["stt_provider"] = provider
        if model:
            self.metadata["stt_model"] = model

    def update_filter(self, filter_name: str, triggered: bool) -> None:
        self.metadata["filter_decisions"][filter_name] = bool(triggered)

    def update_intent(self, intent: str, classify_ms: Optional[float] = None) -> None:
        self.metadata["intent"] = str(intent)
        if classify_ms is not None:
            self.metadata["timings"]["classify_ms"] = round(classify_ms, 2)

    def set_error(self, err_msg: str) -> None:
        self.metadata["error"] = str(err_msg)

    async def save(self) -> None:
        """Write audio bytes and metadata JSON asynchronously."""
        if not is_voice_debug_enabled():
            return

        def _write():
            try:
                DEBUG_DIR.mkdir(parents=True, exist_ok=True)
                audio_path = DEBUG_DIR / self.audio_filename
                json_path = DEBUG_DIR / self.json_filename

                # Write audio file if not already written
                if not audio_path.exists() and self.audio_bytes:
                    audio_path.write_bytes(self.audio_bytes)

                # Write metadata JSON
                total_latency = round((time.perf_counter() - self.t_start) * 1000, 2)
                if not self.metadata["timings"].get("total_ms"):
                    self.metadata["timings"]["total_ms"] = total_latency

                json_path.write_text(json.dumps(self.metadata, indent=2), encoding="utf-8")
                _prune_old_clips(DEBUG_DIR, max_clips=MAX_DEBUG_CLIPS)
            except Exception as e:
                logger.error(f"[VOICE-DEBUG] Failed saving debug capture: {e}")

        await asyncio.to_thread(_write)


async def create_voice_debug_session(
    turn_id: str,
    session_id: str,
    audio_bytes: bytes,
    format_hint: str = "webm",
    mime_type: Optional[str] = None,
) -> Optional[VoiceDebugSession]:
    """Factory creating and persisting initial debug capture session if enabled."""
    if not is_voice_debug_enabled():
        return None
    session = VoiceDebugSession(
        turn_id=turn_id,
        session_id=session_id,
        audio_bytes=audio_bytes,
        format_hint=format_hint,
        mime_type=mime_type,
    )
    # Save initial audio blob
    await session.save()
    return session

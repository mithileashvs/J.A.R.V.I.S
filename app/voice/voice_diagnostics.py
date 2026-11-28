"""
J.A.R.V.I.S. Voice Diagnostic Logger & Telemetry Store
======================================================
Captures per-turn structured voice telemetry with full stage breakdown:
- turn_id, timestamp
- audio_duration_s, endpoint_wait_ms, upload_ms
- stt_provider, stt_model, stt_ms, stt_confidence
- raw_transcript, normalized_transcript, normalize_ms
- intent, intent_confidence, classify_ms, execution_path
- llm_ttft_ms, tts_engine, first_audio_ms, total_ms
- turn_source, continued, gated, normalization_log, cancelled

Writes events to logs/voice_diagnostics.jsonl (rotated at 10 MB).
Maintains in-memory ring buffer (up to 100 turns) for low-latency queries.
"""

import os
import json
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any, Tuple
from collections import deque

logger = logging.getLogger("jarvis-voice-diag")

_MAX_IN_MEMORY_EVENTS = 100
DEFAULT_LOG_FILE = os.path.join("logs", "voice_diagnostics.jsonl")
DEFAULT_MAX_BYTES = 10 * 1024 * 1024  # 10 MB


@dataclass
class VoiceDiagnosticEvent:
    turn_id: str
    timestamp: str  # ISO-8601
    audio_duration_s: float
    endpoint_wait_ms: float = 0.0  # time between speech end and client emitting turn
    upload_ms: float = 0.0
    stt_provider: str = "groq"     # "groq" or "local" / "faster-whisper"
    stt_model: str = "whisper-large-v3-turbo"
    stt_ms: float = 0.0
    stt_confidence: Optional[float] = None
    raw_transcript: str = ""
    normalized_transcript: str = ""
    normalize_ms: float = 0.0
    intent: str = "GENERAL_CHAT"
    intent_confidence: float = 1.0
    classify_ms: float = 0.0
    execution_path: str = "standard"  # "fast", "standard", "tool", "workflow"
    llm_ttft_ms: Optional[float] = None  # time to first token
    tts_engine: str = "piper"
    first_audio_ms: float = 0.0  # time between client turn-sent and first audio chunk playing
    total_ms: float = 0.0
    turn_source: str = "browser_hud"  # "browser_hud", "android", "test"
    continued: bool = False  # True if merged from continuation buffer
    gated: bool = False  # True if had to confirm
    normalization_log: List[Tuple[str, str]] = field(default_factory=list)  # before/after repairs
    cancelled: bool = False

    # Backwards compatibility fields & aliases
    audio_sample_rate: int = 16000
    audio_format: str = "webm"
    audio_bytes: int = 0
    segments_count: int = 1
    reference_resolution: Optional[str] = None
    tool_execution: Optional[str] = None

    def __init__(
        self,
        turn_id: str,
        timestamp: str,
        audio_duration_s: float,
        endpoint_wait_ms: float = 0.0,
        upload_ms: float = 0.0,
        stt_provider: str = "groq",
        stt_model: str = "whisper-large-v3-turbo",
        stt_ms: float = 0.0,
        stt_confidence: Optional[float] = None,
        raw_transcript: str = "",
        normalized_transcript: str = "",
        normalize_ms: float = 0.0,
        intent: str = "GENERAL_CHAT",
        intent_confidence: float = 1.0,
        classify_ms: float = 0.0,
        execution_path: str = "standard",
        llm_ttft_ms: Optional[float] = None,
        tts_engine: str = "piper",
        first_audio_ms: float = 0.0,
        total_ms: float = 0.0,
        turn_source: str = "browser_hud",
        continued: bool = False,
        gated: bool = False,
        normalization_log: Optional[List[Tuple[str, str]]] = None,
        cancelled: bool = False,
        audio_sample_rate: int = 16000,
        audio_format: str = "webm",
        audio_bytes: int = 0,
        segments_count: int = 1,
        reference_resolution: Optional[str] = None,
        tool_execution: Optional[str] = None,
        # Legacy keyword aliases:
        processed_transcript: Optional[str] = None,
        transcription_latency_ms: Optional[float] = None,
        confidence: Optional[float] = None,
        total_response_latency_ms: Optional[float] = None,
    ):
        self.turn_id = str(turn_id)
        self.timestamp = timestamp
        self.audio_duration_s = float(audio_duration_s)
        self.endpoint_wait_ms = float(endpoint_wait_ms)
        self.upload_ms = float(upload_ms)
        self.stt_provider = stt_provider
        self.stt_model = stt_model
        self.stt_ms = float(transcription_latency_ms if transcription_latency_ms is not None else stt_ms)
        self.stt_confidence = confidence if confidence is not None else stt_confidence
        self.raw_transcript = raw_transcript
        self.normalized_transcript = processed_transcript if processed_transcript is not None else normalized_transcript
        self.normalize_ms = float(normalize_ms)
        self.intent = str(intent)
        self.intent_confidence = float(intent_confidence)
        self.classify_ms = float(classify_ms)
        self.execution_path = str(execution_path)
        self.llm_ttft_ms = float(llm_ttft_ms) if llm_ttft_ms is not None else None
        self.tts_engine = tts_engine
        self.first_audio_ms = float(first_audio_ms)
        self.total_ms = float(total_response_latency_ms if total_response_latency_ms is not None else total_ms)
        self.turn_source = turn_source
        self.continued = bool(continued)
        self.gated = bool(gated)
        self.normalization_log = normalization_log if normalization_log is not None else []
        self.cancelled = bool(cancelled)
        self.audio_sample_rate = audio_sample_rate
        self.audio_format = audio_format
        self.audio_bytes = audio_bytes
        self.segments_count = segments_count
        self.reference_resolution = reference_resolution
        self.tool_execution = tool_execution

    @property
    def processed_transcript(self) -> str:
        return self.normalized_transcript

    @property
    def transcription_latency_ms(self) -> float:
        return self.stt_ms

    @property
    def confidence(self) -> Optional[float]:
        return self.stt_confidence

    @property
    def total_response_latency_ms(self) -> float:
        return self.total_ms

    def to_dict(self) -> Dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "timestamp": self.timestamp,
            "audio_duration_s": round(self.audio_duration_s, 2),
            "endpoint_wait_ms": round(self.endpoint_wait_ms, 2),
            "upload_ms": round(self.upload_ms, 2),
            "stt_provider": self.stt_provider,
            "stt_model": self.stt_model,
            "stt_ms": round(self.stt_ms, 2),
            "stt_confidence": round(self.stt_confidence, 2) if self.stt_confidence is not None else None,
            "raw_transcript": self.raw_transcript,
            "normalized_transcript": self.normalized_transcript,
            "normalize_ms": round(self.normalize_ms, 2),
            "intent": self.intent,
            "intent_confidence": round(self.intent_confidence, 2),
            "classify_ms": round(self.classify_ms, 2),
            "execution_path": self.execution_path,
            "llm_ttft_ms": round(self.llm_ttft_ms, 2) if self.llm_ttft_ms is not None else None,
            "tts_engine": self.tts_engine,
            "first_audio_ms": round(self.first_audio_ms, 2),
            "total_ms": round(self.total_ms, 2),
            "turn_source": self.turn_source,
            "continued": self.continued,
            "gated": self.gated,
            "normalization_log": self.normalization_log,
            "cancelled": self.cancelled,
            # Backwards compatibility keys:
            "processed_transcript": self.normalized_transcript,
            "transcription_latency_ms": round(self.stt_ms, 2),
            "confidence": round(self.stt_confidence, 2) if self.stt_confidence is not None else None,
            "total_response_latency_ms": round(self.total_ms, 2),
            "audio_sample_rate": self.audio_sample_rate,
            "audio_format": self.audio_format,
            "audio_bytes": self.audio_bytes,
            "segments_count": self.segments_count,
            "reference_resolution": self.reference_resolution,
            "tool_execution": self.tool_execution,
        }

    def to_summary_string(self) -> str:
        conf_str = f"{self.stt_confidence:.2f}" if self.stt_confidence is not None else "N/A"
        ttft_str = f"{self.llm_ttft_ms:.1f}ms" if self.llm_ttft_ms is not None else "N/A"
        return (
            f"[VOICE-DIAG] Turn {self.turn_id} | STT: {self.stt_provider} ({self.stt_model}) in {self.stt_ms:.1f}ms "
            f"| Dur: {self.audio_duration_s:.2f}s | Conf: {conf_str} | TTFT: {ttft_str} | 1stAud: {self.first_audio_ms:.1f}ms "
            f"| Path: {self.execution_path} | Intent: {self.intent} | Total: {self.total_ms:.1f}ms\n"
            f"  Raw: \"{self.raw_transcript}\"\n"
            f"  Normalized: \"{self.normalized_transcript}\""
        )


class VoiceDiagnosticLogger:
    """Ring-buffer + rotating JSONL disk logger for voice diagnostics."""

    _instance: Optional["VoiceDiagnosticLogger"] = None

    def __init__(
        self,
        capacity: int = _MAX_IN_MEMORY_EVENTS,
        log_file: str = DEFAULT_LOG_FILE,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ):
        self._capacity = capacity
        self._events: deque = deque(maxlen=capacity)
        self._log_file = log_file
        self._max_bytes = max_bytes

    @classmethod
    def get_instance(cls) -> "VoiceDiagnosticLogger":
        if cls._instance is None:
            cls._instance = VoiceDiagnosticLogger()
        return cls._instance

    def _rotate_if_needed(self) -> None:
        """Rotates log file if it exceeds max_bytes (10 MB)."""
        try:
            if os.path.exists(self._log_file) and os.path.getsize(self._log_file) >= self._max_bytes:
                backup = self._log_file + ".1"
                if os.path.exists(backup):
                    os.remove(backup)
                os.rename(self._log_file, backup)
                logger.info(f"[VOICE-DIAG] Rotated {self._log_file} to {backup}")
        except Exception as e:
            logger.warning(f"[VOICE-DIAG] Failed to rotate log file: {e}")

    def record(self, event: VoiceDiagnosticEvent) -> None:
        """Record diagnostic event in in-memory buffer and append to JSONL disk log."""
        self._events.append(event)
        logger.info(event.to_summary_string())

        try:
            os.makedirs(os.path.dirname(self._log_file), exist_ok=True)
            self._rotate_if_needed()
            with open(self._log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(event.to_dict()) + "\n")
        except Exception as e:
            logger.warning(f"[VOICE-DIAG] Failed to append event to JSONL log: {e}")

    def get_recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Retrieve recent diagnostic events newest-first."""
        if self._events:
            events_list = list(self._events)
            return [e.to_dict() for e in reversed(events_list[-limit:])]

        # Fallback to reading from JSONL disk log if memory buffer is empty
        if os.path.exists(self._log_file):
            try:
                with open(self._log_file, "r", encoding="utf-8") as f:
                    lines = [ln.strip() for ln in f if ln.strip()]
                parsed = []
                for ln in reversed(lines[-limit:]):
                    try:
                        parsed.append(json.loads(ln))
                    except Exception:
                        pass
                return parsed
            except Exception as e:
                logger.warning(f"[VOICE-DIAG] Failed reading disk log: {e}")

        return []

    def clear(self) -> None:
        """Clear in-memory events."""
        self._events.clear()


def get_voice_diagnostic_logger() -> VoiceDiagnosticLogger:
    return VoiceDiagnosticLogger.get_instance()

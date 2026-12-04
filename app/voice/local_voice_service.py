"""
J.A.R.V.I.S. Voice Service (Hybrid Cloud Voice Architecture)
============================================================
Cloud-accelerated, privacy-conscious voice pipeline with automatic offline fallback:

  Microphone -> Groq STT (whisper-large-v3-turbo) -> Intent Router / Ollama -> Gemini TTS -> Speakers
                                                                                 │ (quota / error fallback)
                                                                                 ▼
                                                                           Piper TTS (Local Offline)

Hardware & Engines:
- Speech-to-Text: Groq Cloud API (whisper-large-v3-turbo) with local faster-whisper fallback
- Text-to-Speech: Google Gemini API (gemini-3.8-flash-lite-tts, natural male British persona)
- Offline TTS Fallback: Local Piper TTS (models/en_GB-alan-medium.onnx, 22050Hz, British butler)
- Natural Interruption: Instant stop command detection ("stop", "cancel", "be quiet")
- Real-Time Communication: FastAPI WebSocket (/ws/conversation) with base64 WAV frames
- Concurrency & Safety: Non-blocking asynchronous HTTP via httpx, interruptible playback
"""

import asyncio
import base64
import io
import logging
import os
import re
import time
import wave
from typing import Any, Dict, List, Optional, Tuple
import math
import subprocess

import httpx
import numpy as np

from app.voice.voice_vocabulary import (
    build_stt_prompt,
    normalize_speech_transcript,
    repair_filenames,
)

logger = logging.getLogger("jarvis-local-voice")

class STTTranscription(str):
    """
    Subclass of str that preserves full string behavior for all consumers,
    while carrying rich telemetry metadata for diagnostics.
    """
    raw_text: str
    confidence: Optional[float]
    latency_ms: float
    duration_s: float
    segments_count: int
    provider: str
    model: str
    no_speech_prob: Optional[float]

    def __new__(
        cls,
        text: str,
        raw_text: Optional[str] = None,
        confidence: Optional[float] = None,
        latency_ms: float = 0.0,
        duration_s: float = 0.0,
        segments_count: int = 1,
        provider: str = "unknown",
        model: str = "unknown",
        no_speech_prob: Optional[float] = None,
    ):
        obj = super().__new__(cls, text)
        obj.raw_text = raw_text if raw_text is not None else text
        obj.confidence = confidence
        obj.latency_ms = latency_ms
        obj.duration_s = duration_s
        obj.segments_count = segments_count
        obj.provider = provider
        obj.model = model
        obj.no_speech_prob = no_speech_prob
        return obj

# Default model configurations
DEFAULT_WHISPER_MODEL = "small.en"
DEFAULT_PIPER_MODEL_PATH = "models/en_GB-alan-medium.onnx"
DEFAULT_GROQ_STT_MODEL = "whisper-large-v3-turbo"
DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-lite-tts"
DEFAULT_GEMINI_TTS_VOICE = "Charon"  # Natural authoritative male voice
AUDIO_SAMPLE_RATE_WHISPER = 16000
AUDIO_SAMPLE_RATE_PIPER = 22050
AUDIO_SAMPLE_RATE_GEMINI = 24000

# Fast regex to identify stop / cancel commands for instant interruption
_STOP_COMMANDS_RE = re.compile(
    r"^(?:(?:hey|hi|hello|ok)?\s*jarvis[,:\s]*)?(?:stop(?:\s+that)?|cancel(?:\s+that)?|halt|be quiet|shut up|stop speaking|abort|quiet|never mind|nevermind|that's enough|thats enough)[.!]?$",
    re.IGNORECASE,
)


class AudioValidationError(ValueError):
    """Raised when incoming audio fails container sniffing or minimum size checks."""
    def __init__(self, code: str, message: str, sniffed_hex: str = "", size: int = 0):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.sniffed_hex = sniffed_hex
        self.size = size


def validate_audio_container(audio_data: bytes, format_hint: str = "webm") -> str:
    """
    Sniff the audio container before passing to any STT engine.
    Supported containers:
    - EBML / WebM: starts with bytes 1A 45 DF A3
    - RIFF / WAVE: starts with 'RIFF' and bytes 8..12 are 'WAVE'
    - Ogg: starts with 'OggS'
    - MP4 / M4A: bytes 4..8 are 'ftyp'
    If valid, returns the detected container type ('webm', 'wav', 'ogg', 'mp4').
    If invalid or below minimum size/duration, logs first 4 bytes (hex) and size,
    and raises AudioValidationError.
    """
    size = len(audio_data) if audio_data else 0
    first_4 = audio_data[:4] if audio_data else b""
    first_4_hex = " ".join(f"{b:02X}" for b in first_4) if first_4 else "EMPTY"

    MIN_CONTAINER_SIZE = 120  # Minimum viable audio container header size

    if size < MIN_CONTAINER_SIZE:
        logger.warning(
            f"[AUDIO-VALIDATE] Audio payload too small: size={size} bytes < {MIN_CONTAINER_SIZE}, "
            f"sniffed_hex=[{first_4_hex}]"
        )
        raise AudioValidationError(
            "audio_too_short",
            f"Audio payload size ({size} bytes) below minimum threshold ({MIN_CONTAINER_SIZE} bytes)",
            sniffed_hex=first_4_hex,
            size=size,
        )

    # Check EBML / WebM
    if first_4 == b"\x1a\x45\xdf\xa3":
        return "webm"

    # Check RIFF / WAVE
    if first_4 == b"RIFF" and size >= 12 and audio_data[8:12] == b"WAVE":
        return "wav"

    # Check Ogg
    if first_4 == b"OggS":
        return "ogg"

    # Check MP4 / M4A
    if size >= 8 and audio_data[4:8] == b"ftyp":
        return "mp4"

    # If raw PCM was explicitly specified via format_hint
    if (format_hint or "").lower() in ("pcm", "raw") and size >= 3200:
        return "pcm"

    logger.warning(
        f"[AUDIO-VALIDATE] Invalid audio container detected: size={size} bytes, "
        f"sniffed_first_4_hex=[{first_4_hex}] (format_hint='{format_hint}')"
    )
    raise AudioValidationError(
        "audio_invalid_container",
        f"Unrecognized audio container header: [{first_4_hex}] (size={size} bytes)",
        sniffed_hex=first_4_hex,
        size=size,
    )


def is_stop_phrase(text: str) -> bool:
    """Check if the text is an immediate stop command."""
    if not text:
        return False
    return bool(_STOP_COMMANDS_RE.match(text.strip()))


def get_free_vram_mib() -> float:
    """Query NVIDIA driver for available free VRAM in MiB using nvidia-smi."""
    try:
        import shutil
        smi = shutil.which("nvidia-smi") or "nvidia-smi"
        res = subprocess.run(
            [smi, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip().splitlines()[0])
    except Exception:
        pass
    return 0.0


def check_cuda_runtime_loadable() -> bool:
    """
    Check whether dynamic CUDA runtime libraries (specifically cuBLAS)
    can actually be loaded on the host OS. Avoids silent crashes when
    GPU hardware is present but CUDA runtime DLLs are missing.
    """
    import ctypes
    import sys

    if sys.platform == "win32":
        for dll_name in ("cublas64_12.dll", "cublas64_11.dll"):
            try:
                ctypes.CDLL(dll_name)
                return True
            except Exception:
                pass
    else:
        for so_name in ("libcublas.so.12", "libcublas.so.11", "libcublas.so"):
            try:
                ctypes.CDLL(so_name)
                return True
            except Exception:
                pass
    return False


def resolve_stt_device(requested_device: Optional[str] = None) -> Tuple[str, str]:
    """
    Resolve target STT device and compute type with automatic fallback safeguards (Phase 4.5 Item G).
    - Checks STT_DEVICE setting (auto | cuda | cpu)
    - Enforces 1.5GB (1500 MiB) free VRAM headroom guard
    - Disallows CUDA if 8B fallback model is active
    - Automatically falls back to CPU (int8) if CUDA runtime / libraries are unavailable
    Returns (device, compute_type).
    """
    import ctranslate2

    target = (requested_device or os.getenv("STT_DEVICE", "auto")).lower().strip()
    if target == "cpu":
        return ("cpu", "int8")

    # Guard 1: 8B fallback model active check
    active_m = (os.getenv("ACTIVE_MODEL") or "").lower()
    fallback_m = (os.getenv("ACTIVE_FALLBACK_MODEL") or "").lower()
    if ":8b" in active_m or "8b" in fallback_m:
        logger.info("[LOCAL-VOICE] 8B fallback active; forcing CPU for Whisper to conserve VRAM.")
        return ("cpu", "int8")

    # Guard 2: Free VRAM headroom check (minimum 1500 MiB)
    free_vram = get_free_vram_mib()
    if free_vram < 1500.0:
        logger.info(f"[LOCAL-VOICE] Free VRAM ({free_vram:.1f} MiB) < 1500 MiB headroom threshold; forcing CPU for Whisper.")
        return ("cpu", "int8")

    # Guard 3: Check ctranslate2 CUDA availability
    try:
        cuda_count = ctranslate2.get_cuda_device_count()
        if cuda_count <= 0:
            logger.info("[LOCAL-VOICE] No CUDA device reported by ctranslate2; falling back to CPU.")
            return ("cpu", "int8")
    except Exception as e:
        logger.warning(f"[LOCAL-VOICE] Could not query CUDA device count: {e}; falling back to CPU.")
        return ("cpu", "int8")

    # Guard 4: Probe actual cuBLAS dynamic library loadability
    if not check_cuda_runtime_loadable():
        logger.info("[LOCAL-VOICE] CUDA cuBLAS runtime library not loadable on host; falling back to CPU (int8).")
        return ("cpu", "int8")

    return ("cuda", "float16")


class LocalVoiceService:
    """Manages local Whisper STT and Piper TTS engines without external servers."""

    _instance: Optional["LocalVoiceService"] = None

    def __init__(
        self,
        whisper_model_size: str = DEFAULT_WHISPER_MODEL,
        piper_model_path: str = DEFAULT_PIPER_MODEL_PATH,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
    ):
        self.whisper_model_size = whisper_model_size
        self.piper_model_path = piper_model_path
        if device is None or device == "auto":
            resolved_dev, resolved_comp = resolve_stt_device(device)
            self.device = resolved_dev
            self.compute_type = compute_type or resolved_comp
        else:
            self.device = device
            self.compute_type = compute_type or ("float16" if device == "cuda" else "int8")

        self._whisper_model: Any = None
        self._piper_voice: Any = None

        self._is_loading: bool = False
        self._is_ready: bool = False
        self._load_error: Optional[str] = None

        # Lock to ensure sequential audio processing and thread safety
        self._lock = asyncio.Lock()
        # Monotonically increasing active session ID for interruption tracking
        self._active_utterance_id: int = 0
        self._cancelled_utterance_id: int = -1
        self._is_cancelled: bool = False

        # Quota cooldown tracking for cloud services (prevents hammering API on 429)
        self._gemini_quota_cooldown_until: float = 0.0
        self._groq_quota_cooldown_until: float = 0.0

    @classmethod
    def get_instance(cls) -> "LocalVoiceService":
        if cls._instance is None:
            cls._instance = LocalVoiceService()
        return cls._instance

    @property
    def is_ready(self) -> bool:
        return self._is_ready

    @property
    def status_dict(self) -> Dict[str, Any]:
        groq_stt_enabled = os.getenv("GROQ_STT_ENABLED", "false").lower() in ("true", "1", "yes")
        cloud_use_enabled = os.getenv("JARVIS_CLOUD_USE_ENABLED", "false").lower() in ("true", "1", "yes")
        has_groq = bool(os.getenv("GROQ_API_KEY", "").strip()) and groq_stt_enabled and cloud_use_enabled
        has_gemini = bool(os.getenv("GEMINI_API_KEY", "").strip())
        return {
            "ready": self._is_ready,
            "loading": self._is_loading,
            "stt_engine": "groq" if has_groq else "faster-whisper",
            "stt_model": DEFAULT_GROQ_STT_MODEL if has_groq else self.whisper_model_size,
            "tts_engine": "gemini" if has_gemini else "piper",
            "tts_model": os.getenv("GEMINI_TTS_MODEL", DEFAULT_GEMINI_TTS_MODEL) if has_gemini else os.path.basename(self.piper_model_path),
            "fallback_tts": "piper",
            "device": self.device,
            "error": self._load_error,
        }

    async def initialize(self) -> bool:
        """Preload both STT and TTS models in a worker thread."""
        if self._is_ready:
            return True
        if self._is_loading:
            while self._is_loading:
                await asyncio.sleep(0.1)
            return self._is_ready

        self._is_loading = True
        self._load_error = None
        logger.info("[LOCAL-VOICE] Preloading local voice models (faster-whisper + piper)...")

        def _load():
            try:
                from faster_whisper import WhisperModel
                cpu_threads = min(8, max(4, (os.cpu_count() or 8) - 2)) if self.device == "cpu" else 4
                logger.info(f"[LOCAL-VOICE] Loading Whisper '{self.whisper_model_size}' on {self.device} (threads={cpu_threads})...")
                try:
                    w_model = WhisperModel(
                        self.whisper_model_size,
                        device=self.device,
                        compute_type=self.compute_type,
                        cpu_threads=cpu_threads,
                    )
                    # Verify runtime execution on CUDA (catches missing cublas DLLs before actual use)
                    if self.device == "cuda":
                        import numpy as np
                        dummy_test = np.zeros(16000, dtype=np.float32)
                        list(w_model.transcribe(dummy_test, beam_size=1)[0])
                except Exception as w_err:
                    if self.device == "cuda":
                        logger.warning(f"[LOCAL-VOICE] CUDA Whisper initialization/runtime probe failed ({w_err}); falling back to CPU.")
                        self.device = "cpu"
                        self.compute_type = "int8"
                        fallback_threads = min(8, max(4, (os.cpu_count() or 8) - 2))
                        w_model = WhisperModel(
                            self.whisper_model_size,
                            device="cpu",
                            compute_type="int8",
                            cpu_threads=fallback_threads,
                        )
                    else:
                        raise

                from piper import PiperVoice
                logger.info(f"[LOCAL-VOICE] Loading Piper '{self.piper_model_path}'...")
                if not os.path.exists(self.piper_model_path):
                    raise FileNotFoundError(f"Piper voice model not found: {self.piper_model_path}")
                p_voice = PiperVoice.load(self.piper_model_path)

                return w_model, p_voice, None
            except Exception as e:
                logger.error(f"[LOCAL-VOICE] Initialization failed: {e}", exc_info=True)
                return None, None, str(e)

        w_model, p_voice, err = await asyncio.to_thread(_load)
        self._is_loading = False

        if err:
            self._load_error = err
            self._is_ready = False
            return False

        self._whisper_model = w_model
        self._piper_voice = p_voice
        self._is_ready = True
        logger.info("[LOCAL-VOICE] Local voice pipeline initialized successfully.")
        return True

    async def warm_up(self) -> None:
        """Warm Piper TTS and Whisper STT models using the exact same code path as real use."""
        if not self._is_ready:
            return
        try:
            logger.info("[LOCAL-VOICE] Warming Piper TTS and STT models in background...")
            # 1. Tiny synthesis (same code path as real use)
            await self.synthesize("ok")

            # 2. Tiny silent transcription (same code path as real use)
            import io
            import wave
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"\x00\x00" * int(16000 * 0.25))
            silent_wav = buf.getvalue()
            await self.transcribe(silent_wav, format_hint="wav")
            logger.info("[LOCAL-VOICE] Local voice pipeline warm-up complete.")
        except Exception as e:
            logger.warning(f"[LOCAL-VOICE] Voice model warm-up skipped or failed: {e}")

    def cancel_current_turn(self) -> int:
        """Cancel the current in-flight utterance and invalidate audio generation."""
        self._is_cancelled = True
        self._cancelled_utterance_id = self._active_utterance_id
        self._active_utterance_id += 1
        logger.info(f"[LOCAL-VOICE] Turn cancelled. Utterance ID bumped to {self._active_utterance_id}")
        return self._active_utterance_id

    def start_turn(self, utterance_id: Optional[Any] = None) -> int:
        """Register a new speech turn, resetting cancellation state."""
        self._is_cancelled = False
        self._active_utterance_id += 1
        return self._active_utterance_id

    def is_cancelled(self, utterance_id: Optional[Any] = None) -> bool:
        """Check if current state or given utterance has been cancelled."""
        if utterance_id is None:
            return self._is_cancelled
        if isinstance(utterance_id, int):
            return self._is_cancelled and utterance_id == getattr(self, "_cancelled_utterance_id", -1)
        return False

    def is_active_turn(self, utterance_id: Any) -> bool:
        """Check if the given utterance ID is currently active."""
        if self._is_cancelled:
            return False
        if isinstance(utterance_id, int):
            return utterance_id == self._active_utterance_id
        return not self._is_cancelled

    def get_active_utterance_id(self) -> int:
        """Return the current active utterance ID."""
        return self._active_utterance_id

    def clean_text_for_speech(self, text: str) -> str:
        """Remove markdown syntax, links, and code blocks for clean TTS pronunciation."""
        if not text:
            return ""
        # Remove markdown code blocks
        cleaned = re.sub(r"```[\s\S]*?```", "", text)
        cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
        # Remove URLs
        cleaned = re.sub(r"https?://\S+", "", cleaned)
        # Clean markdown formatting so TTS doesn't speak asterisks, headers, hashtags
        cleaned = re.sub(r"[#*`_~]", "", cleaned)
        cleaned = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", cleaned)  # clean links
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned

    def _clean_text_for_speech(self, text: str) -> str:
        return self.clean_text_for_speech(text)

    def format_voice_summary(self, text: str, user_query: str = "") -> str:
        """
        Produce a concise, speech-optimized version of a response for TTS playback.
        Follows Voice-Specific Minimal Speech Rules:
          - Keeps simple spoken answers short and direct (0-5 words for commands, 1-2 sentences for questions).
          - Strips internal execution details, process IDs, and raw exit codes.
          - Avoids reciting multi-item tables, lists, or large code dumps over voice.
          - Preserves full detailed explanations only when explicitly requested.
        """
        if not text or not text.strip():
            return ""

        # Check speak_policy decision
        try:
            from app.ai.persona import speak_policy
            policy = speak_policy(intent=None, success=None, reply=text, user_query=user_query, source="voice")
            if policy == "silent":
                return ""
        except Exception:
            pass

        q_lower = (user_query or "").lower()
        wants_full_detail = any(w in q_lower for w in (
            "in detail", "detailed", "read it out", "read out", "tell me everything",
            "explain fully", "elaborate", "full report"
        ))

        # 1. Clean markdown formatting and URLs
        cleaned = self.clean_text_for_speech(text)
        if wants_full_detail:
            return cleaned

        # 2. Simple command confirmations: 0-5 words
        stripped_lower = text.strip().lower()
        if stripped_lower in ("done.", "done", "opened.", "closed.", "cancelled.", "stopped.", "all set.", "noted.", "ready.", "online."):
            return text.strip()

        # 3. Strip internal tool execution details from spoken text
        cleaned = re.sub(r"—\s*confirmed running\s*\([^)]*\)", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"—\s*verified terminated\.?", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\(PID\s*\d+\)", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\(exit code\s*\d+\)", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        cleaned = re.sub(r"\s+([.,!?;:])", r"\1", cleaned)

        # 4. Handle responses with markdown code blocks
        if "```" in text:
            sentences = self._split_into_sentences(cleaned)
            if sentences and len(sentences) > 0 and len(sentences[0].split()) > 3:
                return sentences[0]
            return "I've displayed the code on screen."

        # 5. Handle multi-line bullet lists, tables, or long reports
        lines = [line.strip() for line in text.strip().split("\n") if line.strip()]
        has_list_or_table = any(l.startswith(("-", "*", "1.", "2.", "|")) for l in lines)
        if has_list_or_table and len(lines) > 3:
            lead_lines = []
            for l in lines:
                if l.startswith(("-", "*", "1.", "2.", "3.", "|", "#")):
                    break
                clean_l = self.clean_text_for_speech(l)
                if clean_l:
                    lead_lines.append(clean_l)
            if lead_lines:
                lead_text = " ".join(lead_lines)
                return lead_text
            return "I have displayed the details on your screen."

        # 6. Concise sentence bounding: keep simple answers to 1-2 clean sentences
        sentences = self._split_into_sentences(cleaned)
        if len(sentences) > 2:
            words = cleaned.split()
            if len(words) <= 45:
                return cleaned
            return " ".join(sentences[:2])

        return cleaned

    def is_stop_phrase(self, text: str) -> bool:
        return is_stop_phrase(text)

    async def transcribe_groq(
        self,
        audio_data: bytes,
        format_hint: str = "wav",
        prompt: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> STTTranscription:
        """
        Transcribe audio bytes using Groq API (whisper-large-v3-turbo).
        Sends recorded audio directly to Groq's high-speed cloud transcription endpoint
        with technical domain context prompting and phonetic normalization.
        """
        groq_key = os.getenv("GROQ_API_KEY", "").strip()
        if not groq_key:
            raise ValueError("GROQ_API_KEY is not configured in backend .env file.")

        if not audio_data or len(audio_data) < 100:
            return STTTranscription("", raw_text="", confidence=0.0, provider="groq", model="none")

        t_start = time.perf_counter()

        # Determine file extension and MIME type
        hint = (format_hint or "wav").lower()
        if "webm" in hint:
            ext, mime = "webm", "audio/webm"
        elif "ogg" in hint:
            ext, mime = "ogg", "audio/ogg"
        elif "mp3" in hint:
            ext, mime = "mp3", "audio/mp3"
        elif "mp4" in hint or "m4a" in hint:
            ext, mime = "m4a", "audio/m4a"
        else:
            ext, mime = "wav", "audio/wav"

        filename = f"microphone_input.{ext}"
        groq_model = os.getenv("GROQ_STT_MODEL", DEFAULT_GROQ_STT_MODEL).strip()

        files = {
            "file": (filename, audio_data, mime),
        }
        prompt_text = prompt or build_stt_prompt(session_id=session_id)
        data = {
            "model": groq_model,
            "response_format": "verbose_json",
            "language": "en",
            "prompt": prompt_text,
            "temperature": "0.0",
        }
        headers = {
            "Authorization": f"Bearer {groq_key}",
        }

        async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=10.0)) as client:
            try:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    files=files,
                    data=data,
                    headers=headers,
                )
            except httpx.RequestError as exc:
                logger.error(f"[GROQ-STT] Network error connecting to Groq: {exc}")
                raise RuntimeError(f"Network error connecting to Groq STT: {exc}") from exc

        latency_ms = round((time.perf_counter() - t_start) * 1000, 2)

        if resp.status_code == 200:
            try:
                res_json = resp.json()
                raw_text = (res_json.get("text") or "").strip()
                duration_s = float(res_json.get("duration") or 0.0)
                segments = res_json.get("segments") or []

                # Estimate transcription confidence from average log probabilities
                confidence = None
                no_speech_p = None
                if segments:
                    logprobs = [s.get("avg_logprob") for s in segments if s.get("avg_logprob") is not None]
                    if logprobs:
                        avg_lp = sum(logprobs) / len(logprobs)
                        confidence = min(1.0, max(0.0, math.exp(avg_lp)))
                    nsp_list = [s.get("no_speech_prob") for s in segments if s.get("no_speech_prob") is not None]
                    if nsp_list:
                        no_speech_p = max(nsp_list)

                # Apply technical normalization
                processed_text = normalize_speech_transcript(raw_text)
                logger.info(
                    f"[GROQ-STT] Transcribed ({latency_ms:.1f}ms, dur={duration_s:.1f}s, conf={confidence}, no_speech={no_speech_p}): "
                    f"raw='{raw_text[:50]}' -> norm='{processed_text[:50]}'"
                )
                return STTTranscription(
                    processed_text,
                    raw_text=raw_text,
                    confidence=confidence,
                    latency_ms=latency_ms,
                    duration_s=duration_s,
                    segments_count=len(segments),
                    provider="groq",
                    model=groq_model,
                    no_speech_prob=no_speech_p,
                )
            except Exception as e:
                logger.error(f"[GROQ-STT] JSON decode error: {e}")
                raise RuntimeError(f"Failed to parse Groq response: {e}") from e
        elif resp.status_code == 401:
            logger.error("[GROQ-STT] Authentication failed: invalid GROQ_API_KEY.")
            raise PermissionError("Groq authentication failed: GROQ_API_KEY is invalid.")
        elif resp.status_code == 429:
            logger.error("[GROQ-STT] Groq rate limit / quota exceeded (HTTP 429).")
            raise RuntimeError("Groq STT quota/rate limit exceeded (HTTP 429).")
        else:
            err_msg = resp.text[:200]
            logger.error(f"[GROQ-STT] Transcription error ({resp.status_code}): {err_msg}")
            raise RuntimeError(f"Groq STT error ({resp.status_code}): {err_msg}")

    async def _transcribe_local_whisper(
        self,
        audio_data: bytes,
        format_hint: str = "wav",
        prompt: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> STTTranscription:
        """Transcribe audio bytes using local faster-whisper model with technical priming."""
        if not self._is_ready:
            success = await self.initialize()
            if not success:
                raise RuntimeError(f"Voice pipeline not initialized: {self._load_error}")

        if not audio_data or len(audio_data) < 100:
            return STTTranscription("", raw_text="", confidence=0.0, provider="faster-whisper", model=self.whisper_model_size)

        t_start = time.perf_counter()
        prompt_text = prompt or build_stt_prompt(session_id=session_id)

        def _do_transcribe():
            try:
                audio_input: Any = io.BytesIO(audio_data)
                if len(audio_data) >= 12 and audio_data[:4] == b"RIFF" and audio_data[8:12] == b"WAVE":
                    pass
                elif (format_hint or "").lower() in ("pcm", "raw"):
                    pcm_array = np.frombuffer(audio_data, dtype=np.int16).astype(np.float32) / 32768.0
                    audio_input = pcm_array

                whisper_beam = int(os.getenv("WHISPER_BEAM_SIZE", "1"))
                segments, info = self._whisper_model.transcribe(
                    audio_input,
                    beam_size=whisper_beam,
                    temperature=0.0,
                    language="en",
                    initial_prompt=prompt_text,
                    condition_on_previous_text=False,
                    vad_filter=True,
                    vad_parameters=dict(min_silence_duration_ms=400),
                )
                seg_list = list(segments)
                raw_text = " ".join(s.text for s in seg_list).strip()

                confidence = None
                no_speech_p = None
                if seg_list:
                    avg_lp = sum(s.avg_logprob for s in seg_list) / len(seg_list)
                    confidence = min(1.0, max(0.0, math.exp(avg_lp)))
                    nsp_list = [getattr(s, "no_speech_prob", None) for s in seg_list if getattr(s, "no_speech_prob", None) is not None]
                    if nsp_list:
                        no_speech_p = max(nsp_list)

                duration_s = getattr(info, "duration", 0.0) if info else 0.0
                processed_text = normalize_speech_transcript(raw_text)
                return processed_text, raw_text, confidence, duration_s, len(seg_list), no_speech_p
            except Exception as e:
                err_str = str(e).lower()
                if ("cublas" in err_str or "cuda" in err_str) and self.device == "cuda":
                    logger.warning(f"[LOCAL-VOICE] In-flight CUDA STT transcription failure ({e}); reloading Whisper on CPU (int8) and retrying...")
                    try:
                        from faster_whisper import WhisperModel
                        self.device = "cpu"
                        self.compute_type = "int8"
                        self._whisper_model = WhisperModel(
                            self.whisper_model_size,
                            device="cpu",
                            compute_type="int8",
                            cpu_threads=min(8, max(4, (os.cpu_count() or 8) - 2)),
                        )
                        retry_segs, retry_info = self._whisper_model.transcribe(
                            audio_input,
                            beam_size=whisper_beam,
                            temperature=0.0,
                            language="en",
                            initial_prompt=prompt_text,
                            condition_on_previous_text=False,
                            vad_filter=True,
                            vad_parameters=dict(min_silence_duration_ms=400),
                        )
                        retry_list = list(retry_segs)
                        retry_raw = " ".join(s.text for s in retry_list).strip()
                        retry_conf = None
                        retry_nsp = None
                        if retry_list:
                            avg_lp = sum(s.avg_logprob for s in retry_list) / len(retry_list)
                            retry_conf = min(1.0, max(0.0, math.exp(avg_lp)))
                            nsp_list = [getattr(s, "no_speech_prob", None) for s in retry_list if getattr(s, "no_speech_prob", None) is not None]
                            if nsp_list:
                                retry_nsp = max(nsp_list)
                        retry_dur = getattr(retry_info, "duration", 0.0) if retry_info else 0.0
                        retry_proc = normalize_speech_transcript(retry_raw)
                        return retry_proc, retry_raw, retry_conf, retry_dur, len(retry_list), retry_nsp
                    except Exception as retry_err:
                        logger.error(f"[LOCAL-VOICE] In-flight CPU fallback retry failed: {retry_err}", exc_info=True)
                logger.error(f"[LOCAL-VOICE] STT transcription error: {e}", exc_info=True)
                return "", "", 0.0, 0.0, 0, None

        proc_text, raw_text, conf, dur_s, seg_count, no_speech_p = await asyncio.to_thread(_do_transcribe)
        latency_ms = round((time.perf_counter() - t_start) * 1000, 2)
        return STTTranscription(
            proc_text,
            raw_text=raw_text,
            confidence=conf,
            latency_ms=latency_ms,
            duration_s=dur_s,
            segments_count=seg_count,
            provider="faster-whisper",
            model=self.whisper_model_size,
            no_speech_prob=no_speech_p,
        )

    async def transcribe(
        self,
        audio_data: bytes,
        format_hint: str = "wav",
        prefer_local: bool = False,
        prompt: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> STTTranscription:
        """
        Transcribe audio bytes.
        Primary: Groq Cloud API (whisper-large-v3-turbo) when GROQ_API_KEY is present.
        Fallback/Offline: faster-whisper when prefer_local=True or GROQ_API_KEY is not set or errors.
        """
        # Server-side audio container sniffing and validation before calling any engine
        detected_format = validate_audio_container(audio_data, format_hint=format_hint)
        format_hint = detected_format

        res: Optional[STTTranscription] = None
        groq_stt_enabled = os.getenv("GROQ_STT_ENABLED", "false").lower() in ("true", "1", "yes")
        cloud_use_enabled = os.getenv("JARVIS_CLOUD_USE_ENABLED", "false").lower() in ("true", "1", "yes")
        groq_key = os.getenv("GROQ_API_KEY", "").strip()
        use_groq = groq_stt_enabled and cloud_use_enabled and bool(groq_key) and not prefer_local

        if use_groq:
            try:
                res = await self.transcribe_groq(audio_data, format_hint=format_hint, prompt=prompt, session_id=session_id)
            except Exception as cloud_err:
                logger.warning(f"[VOICE-STT] Groq STT failed ({cloud_err}); falling back to local faster-whisper.")
                try:
                    local_res = await self._transcribe_local_whisper(audio_data, format_hint=format_hint, prompt=prompt, session_id=session_id)
                    if local_res and str(local_res).strip():
                        res = local_res
                except Exception as local_err:
                    logger.error(f"[VOICE-STT] Local whisper fallback also failed after Groq failure: {local_err}")
                    raise RuntimeError(
                        f"Speech recognition failed on both cloud and local engines. "
                        f"Cloud (Groq) error: {cloud_err} | Local (faster-whisper) error: {local_err}"
                    ) from local_err
                if res is None:
                    raise cloud_err
        else:
            res = await self._transcribe_local_whisper(audio_data, format_hint=format_hint, prompt=prompt, session_id=session_id)

        # Apply domain-aware spoken filename repair
        if res and str(res).strip():
            repaired = repair_filenames(str(res))
            if repaired != str(res):
                return STTTranscription(
                    repaired,
                    raw_text=res.raw_text,
                    confidence=res.confidence,
                    latency_ms=res.latency_ms,
                    duration_s=res.duration_s,
                    segments_count=res.segments_count,
                    provider=res.provider,
                    model=res.model,
                    no_speech_prob=getattr(res, "no_speech_prob", None),
                )

        return res

    def _split_into_sentences(self, text: str) -> List[str]:
        """Split text into spoken sentences/clauses for low-latency streaming TTS."""
        if not text:
            return []
        cleaned = re.sub(r"[#*`_~]", "", text)
        cleaned = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", cleaned)  # clean links
        cleaned = re.sub(r"\n+", " ", cleaned).strip()

        # Split on sentence boundaries (. ! ? :) or line breaks
        parts = re.split(r"(?<=[.!?])\s+", cleaned)
        sentences = [p.strip() for p in parts if p.strip()]
        return sentences if sentences else [cleaned]

    def _ensure_wav_format(self, raw_audio: bytes, mime_type: str = "audio/wav") -> bytes:
        """Ensure raw audio bytes have a valid RIFF/WAVE header for standard browser playback."""
        if len(raw_audio) >= 12 and raw_audio[:4] == b"RIFF" and raw_audio[8:12] == b"WAVE":
            return raw_audio

        # Wrap raw PCM or arbitrary audio bytes into standard 16-bit mono WAV
        sample_rate = AUDIO_SAMPLE_RATE_GEMINI
        if "rate=" in mime_type.lower():
            try:
                m = re.search(r"rate=(\d+)", mime_type.lower())
                if m:
                    sample_rate = int(m.group(1))
            except Exception:
                pass

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(raw_audio)
        return buf.getvalue()

    async def synthesize_gemini(
        self,
        text: str,
        utterance_id: Optional[int] = None,
    ) -> Optional[List[Tuple[str, bytes]]]:
        """
        Synthesize text into speech using Google Gemini API (gemini-3.8-flash-lite-tts).
        Uses natural British English male persona (Charon/Fenrir/Puck).
        Returns list of (sentence, wav_bytes) or None on failure/quota.
        """
        gemini_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
        if not gemini_key:
            logger.debug("[GEMINI-TTS] GEMINI_API_KEY not configured. Falling back to Piper.")
            return None

        # Check if quota cooldown is active (do not repeatedly retry after quota error)
        now = time.time()
        if now < self._gemini_quota_cooldown_until:
            rem = int(self._gemini_quota_cooldown_until - now)
            logger.debug(f"[GEMINI-TTS] Quota cooldown active ({rem}s remaining). Skipping to Piper.")
            return None

        sentences = self._split_into_sentences(text)
        if not sentences:
            return []

        model = os.getenv("GEMINI_TTS_MODEL", DEFAULT_GEMINI_TTS_MODEL).strip()
        voice_name = os.getenv("GEMINI_TTS_VOICE", DEFAULT_GEMINI_TTS_VOICE).strip()
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"x-goog-api-key": gemini_key}

        results: List[Tuple[str, bytes]] = []

        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0)) as client:
            for s in sentences:
                if (self._is_cancelled and utterance_id == getattr(self, "_cancelled_utterance_id", -1)) or (utterance_id is not None and utterance_id != self._active_utterance_id):
                    logger.info("[GEMINI-TTS] Turn cancelled during Gemini synthesis.")
                    break

                cleaned_s = self.clean_text_for_speech(s)
                if not cleaned_s:
                    continue

                payload = {
                    "contents": [
                        {
                            "parts": [{"text": cleaned_s}]
                        }
                    ],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {
                                "prebuiltVoiceConfig": {
                                    "voiceName": voice_name
                                }
                            }
                        }
                    }
                }

                try:
                    resp = await client.post(endpoint, json=payload, headers=headers)
                except httpx.RequestError as exc:
                    logger.warning(f"[GEMINI-TTS] Network error calling Gemini TTS: {exc}. Falling back to Piper.")
                    return None

                if resp.status_code == 200:
                    try:
                        res_json = resp.json()
                        candidates = res_json.get("candidates", [])
                        if not candidates:
                            logger.warning("[GEMINI-TTS] Empty candidates from Gemini. Falling back to Piper.")
                            return None

                        parts = candidates[0].get("content", {}).get("parts", [])
                        audio_b64 = None
                        mime_type = "audio/wav"
                        for p in parts:
                            inline = p.get("inlineData") or p.get("inline_data")
                            if inline and "data" in inline:
                                audio_b64 = inline["data"]
                                mime_type = inline.get("mimeType") or inline.get("mime_type") or "audio/wav"
                                break

                        if not audio_b64:
                            logger.warning("[GEMINI-TTS] No audio data in Gemini response part. Falling back to Piper.")
                            return None

                        raw_audio = base64.b64decode(audio_b64)
                        wav_audio = self._ensure_wav_format(raw_audio, mime_type)
                        results.append((s, wav_audio))
                    except Exception as parse_err:
                        logger.error(f"[GEMINI-TTS] Parsing error: {parse_err}. Falling back to Piper.")
                        return None
                elif resp.status_code == 429:
                    # HTTP 429: Rate limit / quota exhausted - enter 5-minute cooldown
                    self._gemini_quota_cooldown_until = time.time() + 300.0
                    logger.warning("[GEMINI-TTS] Gemini quota exceeded (HTTP 429). Entering cooldown (300s). Falling back to Piper.")
                    return None
                else:
                    logger.warning(f"[GEMINI-TTS] Gemini API error ({resp.status_code}): {resp.text[:150]}. Falling back to Piper.")
                    return None

        return results if results else None

    async def _synthesize_piper(
        self,
        text: str,
        utterance_id: Optional[int] = None,
    ) -> List[Tuple[str, bytes]]:
        """Synthesize text using local offline Piper TTS (British butler persona)."""
        if not self._is_ready:
            success = await self.initialize()
            if not success:
                raise RuntimeError(f"Voice pipeline not initialized: {self._load_error}")

        if utterance_id is None:
            self._is_cancelled = False
            self._active_utterance_id += 1
            expected_id = self._active_utterance_id
        else:
            expected_id = utterance_id

        sentences = self._split_into_sentences(text)
        results: List[Tuple[str, bytes]] = []

        def _synth_sentence(sentence: str) -> Optional[bytes]:
            if (self._is_cancelled and expected_id == getattr(self, "_cancelled_utterance_id", -1)) or expected_id != self._active_utterance_id:
                return None
            try:
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wav_file:
                    wav_file.setnchannels(1)
                    wav_file.setsampwidth(2)
                    wav_file.setframerate(self._piper_voice.config.sample_rate)
                    for chunk in self._piper_voice.synthesize(sentence):
                        wav_file.writeframes(chunk.audio_int16_bytes)
                return buf.getvalue()
            except Exception as e:
                logger.error(f"[LOCAL-VOICE] Piper TTS synthesis error for '{sentence[:30]}': {e}")
                return None

        for s in sentences:
            if (self._is_cancelled and expected_id == getattr(self, "_cancelled_utterance_id", -1)) or expected_id != self._active_utterance_id:
                logger.info("[LOCAL-VOICE] Synthesis aborted due to turn cancellation.")
                break
            wav_bytes = await asyncio.to_thread(_synth_sentence, s)
            if wav_bytes:
                results.append((s, wav_bytes))

        return results

    async def synthesize_sentence(
        self,
        sentence: str,
        utterance_id: Optional[int] = None,
        engine: Optional[str] = None,
    ) -> Optional[Tuple[str, bytes]]:
        """
        Synthesize a single sentence immediately for sentence-pipelined streaming TTS.
        Returns (sentence_text, wav_bytes) or None on error / cancellation.
        """
        if not sentence or not sentence.strip():
            return None

        cleaned = self.clean_text_for_speech(sentence.strip())
        if not cleaned:
            return None

        expected_id = self._active_utterance_id if utterance_id is None else utterance_id
        if self._is_cancelled or (utterance_id is not None and utterance_id != self._active_utterance_id):
            return None

        target_engine = (engine or os.getenv("TTS_ENGINE", "auto")).lower()

        # 1. Local-first Piper TTS on auto / local / piper
        if target_engine in ("piper", "local", "auto"):
            if not self._is_ready:
                ok = await self.initialize()
            else:
                ok = True
            if ok:
                def _synth() -> Optional[bytes]:
                    if self._is_cancelled or expected_id != self._active_utterance_id:
                        return None
                    try:
                        buf = io.BytesIO()
                        with wave.open(buf, "wb") as wav_file:
                            wav_file.setnchannels(1)
                            wav_file.setsampwidth(2)
                            wav_file.setframerate(self._piper_voice.config.sample_rate)
                            for chunk in self._piper_voice.synthesize(cleaned):
                                wav_file.writeframes(chunk.audio_int16_bytes)
                        return buf.getvalue()
                    except Exception as e:
                        logger.error(f"[LOCAL-VOICE] Piper synthesis error for '{cleaned[:30]}': {e}")
                        return None

                wav = await asyncio.to_thread(_synth)
                if wav:
                    return (cleaned, wav)

        # 2. Gemini TTS if Piper unavailable or explicitly requested
        if target_engine in ("gemini", "cloud") or (target_engine == "auto" and os.getenv("GEMINI_API_KEY", "").strip()):
            if os.getenv("GEMINI_API_KEY", "").strip():
                try:
                    gemini_res = await self.synthesize_gemini(cleaned, utterance_id=expected_id)
                    if gemini_res and len(gemini_res) > 0:
                        return gemini_res[0]
                except Exception as e:
                    logger.debug(f"[VOICE-TTS] Single-sentence Gemini TTS failed: {e}. Falling back to Piper.")

        return None

    async def synthesize(
        self,
        text: str,
        utterance_id: Optional[int] = None,
        engine: Optional[str] = None,
    ) -> List[Tuple[str, bytes]]:
        """
        Synthesize text into a list of (sentence_text, wav_bytes).
        Primary: Local offline Piper TTS (local-first).
        Fallback: Google Gemini TTS (cloud).
        """
        if utterance_id is None:
            self._is_cancelled = False
            self._active_utterance_id += 1
            expected_id = self._active_utterance_id
        else:
            expected_id = utterance_id

        target_engine = (engine or os.getenv("TTS_ENGINE", "auto")).lower()

        # 1. Local-first Piper TTS on auto / local / piper
        if target_engine in ("piper", "local", "auto"):
            piper_results = await self._synthesize_piper(text, utterance_id=expected_id)
            if piper_results:
                return piper_results

        # 2. Gemini TTS if Piper unavailable or explicitly requested
        if target_engine in ("gemini", "cloud") or (target_engine == "auto" and os.getenv("GEMINI_API_KEY", "").strip()):
            if os.getenv("GEMINI_API_KEY", "").strip():
                try:
                    gemini_results = await self.synthesize_gemini(text, utterance_id=expected_id)
                    if gemini_results is not None and len(gemini_results) > 0:
                        logger.info(f"[VOICE-TTS] Synthesized {len(gemini_results)} sentences with Gemini TTS.")
                        return gemini_results
                except Exception as e:
                    logger.warning(f"[VOICE-TTS] Gemini TTS failed with exception: {e}. Falling back to Piper.")

        # Final local fallback
        return await self._synthesize_piper(text, utterance_id=expected_id)

    @staticmethod
    def wav_to_base64(wav_bytes: bytes) -> str:
        """Encode raw WAV bytes as base64 string for WebSocket transmission."""
        return base64.b64encode(wav_bytes).decode("ascii")


# Module-level convenience functions
def get_voice_service() -> LocalVoiceService:
    return LocalVoiceService.get_instance()

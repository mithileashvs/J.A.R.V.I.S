"""
Backward-compatibility facade for app.voice.local_voice_service.
"""
from app.voice.local_voice_service import (
    LocalVoiceService,
    STTTranscription,
    get_voice_service,
    is_stop_phrase,
    DEFAULT_WHISPER_MODEL,
    DEFAULT_PIPER_MODEL_PATH,
    DEFAULT_GROQ_STT_MODEL,
    DEFAULT_GEMINI_TTS_MODEL,
    DEFAULT_GEMINI_TTS_VOICE,
)

__all__ = [
    "LocalVoiceService",
    "STTTranscription",
    "get_voice_service",
    "is_stop_phrase",
    "DEFAULT_WHISPER_MODEL",
    "DEFAULT_PIPER_MODEL_PATH",
    "DEFAULT_GROQ_STT_MODEL",
    "DEFAULT_GEMINI_TTS_MODEL",
    "DEFAULT_GEMINI_TTS_VOICE",
]

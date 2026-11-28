"""
JARVIS Voice Package.

Provides local speech-to-text (faster-whisper), Piper neural TTS,
and WebSocket-based voice conversation pipeline.
"""

from . import local_voice_service
from . import agent_process

__all__ = [
    "local_voice_service",
    "agent_process",
]

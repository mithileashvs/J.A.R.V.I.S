"""
JARVIS Voice Vocabulary Facade.
Re-exports from app.voice.voice_vocabulary.
"""
from app.voice.voice_vocabulary import (
    DEFAULT_TECHNICAL_VOCABULARY,
    get_stt_context_prompt,
    normalize_speech_transcript,
    is_low_confidence_utterance,
)

__all__ = [
    "DEFAULT_TECHNICAL_VOCABULARY",
    "get_stt_context_prompt",
    "normalize_speech_transcript",
    "is_low_confidence_utterance",
]

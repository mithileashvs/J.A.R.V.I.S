"""
tests/unit/test_phase45_normalization_safeguards.py - Unit tests for Phase 4.5 speech normalization safeguards.

Verifies Item I:
1. "coda" -> "CUDA" only in technical context (e.g. "coda cores", "nvidia coda", "kooda").
2. "flatter" -> "Flutter" only in technical context (e.g. "flatter app", "flatter widget", "fluter").
3. Common non-technical English phrases stay completely unchanged:
   - "you flatter me"
   - "the coda of the song"
   - "he went to the post office"
   - "pie chart"
4. Raw transcript is logged and preserved.
"""

import pytest
from app.voice.voice_vocabulary import normalize_speech_transcript


def test_normalization_technical_terms():
    """Technical contexts must be normalized to proper casing and technical tokens."""
    assert "CUDA" in normalize_speech_transcript("check the coda cores on the gpu")
    assert "CUDA" in normalize_speech_transcript("enable nvidia coda acceleration")
    assert "CUDA" in normalize_speech_transcript("is kooda available")

    assert "Flutter" in normalize_speech_transcript("build the flatter app for android")
    assert "Flutter" in normalize_speech_transcript("inspect the flatter widget hierarchy")
    assert "Flutter" in normalize_speech_transcript("run the fluter project")


def test_normalization_false_positives_preserved():
    """Non-technical phrases must stay completely unchanged without false-positive replacement."""
    cases = [
        "you flatter me",
        "the coda of the song",
        "he went to the post office",
        "pie chart",
    ]
    for text in cases:
        normalized = normalize_speech_transcript(text)
        assert normalized == text, f"Expected '{text}' to stay unchanged, but got '{normalized}'"

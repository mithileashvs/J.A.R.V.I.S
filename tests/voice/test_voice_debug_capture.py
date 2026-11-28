"""
tests/voice/test_voice_debug_capture.py - Unit tests for Opt-In Voice Debug Capture.
"""

import os
import json
import pytest
from pathlib import Path
from app.voice.voice_debug import (
    is_voice_debug_enabled,
    create_voice_debug_session,
    _prune_old_clips,
    MAX_DEBUG_CLIPS,
)


def test_is_voice_debug_enabled(monkeypatch):
    monkeypatch.delenv("JARVIS_VOICE_DEBUG_CAPTURE", raising=False)
    assert is_voice_debug_enabled() is False

    monkeypatch.setenv("JARVIS_VOICE_DEBUG_CAPTURE", "0")
    assert is_voice_debug_enabled() is False

    monkeypatch.setenv("JARVIS_VOICE_DEBUG_CAPTURE", "1")
    assert is_voice_debug_enabled() is True

    monkeypatch.setenv("JARVIS_VOICE_DEBUG_CAPTURE", "true")
    assert is_voice_debug_enabled() is True


@pytest.mark.asyncio
async def test_debug_session_save_and_update(tmp_path, monkeypatch):
    test_dir = tmp_path / "voice_debug"
    monkeypatch.setattr("app.voice.voice_debug.DEBUG_DIR", test_dir)
    monkeypatch.setenv("JARVIS_VOICE_DEBUG_CAPTURE", "1")

    audio_data = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00" + b"\x00" * 32
    session = await create_voice_debug_session(
        turn_id="turn_42",
        session_id="sess_1",
        audio_bytes=audio_data,
        format_hint="wav",
    )
    assert session is not None

    # Verify initial audio and json were written
    audio_path = test_dir / session.audio_filename
    json_path = test_dir / session.json_filename
    assert audio_path.exists()
    assert audio_path.read_bytes() == audio_data
    assert json_path.exists()

    # Update metadata
    session.update_stt("hello jarvis", "hello jarvis", confidence=0.92, duration_s=1.2, stt_ms=45.0)
    session.update_filter("is_whisper_hallucination", False)
    session.update_filter("looks_incomplete", False)
    session.update_intent("GREETING", classify_ms=10.5)
    await session.save()

    saved_data = json.loads(json_path.read_text(encoding="utf-8"))
    assert saved_data["turn_id"] == "turn_42"
    assert saved_data["raw_transcript"] == "hello jarvis"
    assert saved_data["stt_confidence"] == 0.92
    assert saved_data["intent"] == "GREETING"
    assert saved_data["timings"]["stt_ms"] == 45.0
    assert saved_data["timings"]["classify_ms"] == 10.5
    assert saved_data["filter_decisions"]["is_whisper_hallucination"] is False


def test_prune_old_clips(tmp_path):
    test_dir = tmp_path / "voice_debug"
    test_dir.mkdir(parents=True, exist_ok=True)

    # Create 55 audio files with sidecars
    for i in range(55):
        audio_f = test_dir / f"clip_{i:03d}.webm"
        json_f = test_dir / f"clip_{i:03d}.json"
        audio_f.write_bytes(b"dummy")
        json_f.write_text("{}", encoding="utf-8")
        # Give artificial timestamp
        os.utime(audio_f, (1000 + i, 1000 + i))
        os.utime(json_f, (1000 + i, 1000 + i))

    _prune_old_clips(test_dir, max_clips=50)

    remaining_audio = list(test_dir.glob("*.webm"))
    remaining_json = list(test_dir.glob("*.json"))
    assert len(remaining_audio) == 50
    assert len(remaining_json) == 50

    # Oldest 5 (000..004) should have been pruned
    assert not (test_dir / "clip_000.webm").exists()
    assert not (test_dir / "clip_004.webm").exists()
    # Newer ones (005..054) should exist
    assert (test_dir / "clip_005.webm").exists()
    assert (test_dir / "clip_054.webm").exists()

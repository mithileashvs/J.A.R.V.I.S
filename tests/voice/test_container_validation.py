"""
tests/voice/test_container_validation.py

Unit and regression tests for server-side audio container sniffing and validation.
Ensures that invalid or truncated containers (e.g. post-discard blobs missing EBML header)
fail validation immediately with error code 'audio_invalid_container' or 'audio_too_short'
BEFORE calling any STT engine (Groq or faster-whisper).
"""

import pytest
from unittest.mock import AsyncMock, patch

from app.voice.local_voice_service import (
    LocalVoiceService,
    validate_audio_container,
    AudioValidationError,
)


def test_validate_valid_containers():
    # 1. WebM / EBML
    webm_buf = bytes([0x1A, 0x45, 0xDF, 0xA3]) + b"\x00" * 150
    assert validate_audio_container(webm_buf, "webm") == "webm"

    # 2. WAV / RIFF
    wav_buf = b"RIFF" + b"\x00\x00\x00\x00" + b"WAVE" + b"\x00" * 150
    assert validate_audio_container(wav_buf, "wav") == "wav"

    # 3. Ogg
    ogg_buf = b"OggS" + b"\x00" * 150
    assert validate_audio_container(ogg_buf, "ogg") == "ogg"

    # 4. MP4
    mp4_buf = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 150
    assert validate_audio_container(mp4_buf, "mp4") == "mp4"


def test_validate_invalid_container_rejects_and_identifies_hex():
    # Simulates corrupted post-discard stream starting with 8C 81 00 F0
    bad_audio = bytes([0x8C, 0x81, 0x00, 0xF0]) + b"\x00" * 200
    with pytest.raises(AudioValidationError) as exc_info:
        validate_audio_container(bad_audio, "webm")

    err = exc_info.value
    assert err.code == "audio_invalid_container"
    assert "8C 81 00 F0" in str(err) or "8C 81 00 F0" in err.sniffed_hex


def test_validate_too_short_payload():
    short_audio = b"\x1A\x45\xDF\xA3" + b"\x00" * 10
    with pytest.raises(AudioValidationError) as exc_info:
        validate_audio_container(short_audio, "webm")

    err = exc_info.value
    assert err.code == "audio_too_short"


@pytest.mark.asyncio
async def test_transcribe_guards_engines_against_invalid_containers():
    """Verify neither Groq nor local whisper engine is ever invoked on invalid container."""
    svc = LocalVoiceService.get_instance()
    bad_audio = bytes([0xDE, 0xAD, 0xBE, 0xEF]) + b"\xFF" * 200

    with patch.object(svc, "transcribe_groq", new_callable=AsyncMock) as mock_groq, \
         patch.object(svc, "_transcribe_local_whisper", new_callable=AsyncMock) as mock_whisper:

        with pytest.raises(AudioValidationError) as exc_info:
            await svc.transcribe(bad_audio, format_hint="webm")

        assert exc_info.value.code == "audio_invalid_container"
        mock_groq.assert_not_called()
        mock_whisper.assert_not_called()

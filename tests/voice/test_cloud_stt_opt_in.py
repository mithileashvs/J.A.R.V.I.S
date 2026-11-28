"""
tests/voice/test_cloud_stt_opt_in.py

Unit tests for Cloud STT opt-in policy and error preservation:
- Groq STT must ONLY be used when GROQ_STT_ENABLED=true AND JARVIS_CLOUD_USE_ENABLED=true AND GROQ_API_KEY exists.
- Default must be local faster-whisper.
- If Groq fails and local fallback also fails, both errors must be preserved in log and exception message.
"""

import pytest
from unittest.mock import AsyncMock, patch

from app.voice.local_voice_service import LocalVoiceService, STTTranscription


VALID_WEBM = bytes([0x1A, 0x45, 0xDF, 0xA3]) + b"\x00" * 150


@pytest.mark.asyncio
async def test_groq_not_used_when_stt_disabled_even_if_key_exists(monkeypatch):
    """When GROQ_API_KEY exists but GROQ_STT_ENABLED is false, local whisper must be used."""
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_test_key_12345")
    monkeypatch.setenv("GROQ_STT_ENABLED", "false")
    monkeypatch.setenv("JARVIS_CLOUD_USE_ENABLED", "true")

    svc = LocalVoiceService.get_instance()
    with patch.object(svc, "transcribe_groq", new_callable=AsyncMock) as mock_groq, \
         patch.object(svc, "_transcribe_local_whisper", new_callable=AsyncMock) as mock_whisper:
        mock_whisper.return_value = STTTranscription("local text", provider="faster-whisper", model="small.en")

        res = await svc.transcribe(VALID_WEBM, format_hint="webm")

        mock_groq.assert_not_called()
        mock_whisper.assert_called_once()
        assert res.provider == "faster-whisper"


@pytest.mark.asyncio
async def test_groq_not_used_when_cloud_use_disabled_even_if_stt_enabled(monkeypatch):
    """When GROQ_STT_ENABLED is true but JARVIS_CLOUD_USE_ENABLED is false, local whisper must be used."""
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_test_key_12345")
    monkeypatch.setenv("GROQ_STT_ENABLED", "true")
    monkeypatch.setenv("JARVIS_CLOUD_USE_ENABLED", "false")

    svc = LocalVoiceService.get_instance()
    with patch.object(svc, "transcribe_groq", new_callable=AsyncMock) as mock_groq, \
         patch.object(svc, "_transcribe_local_whisper", new_callable=AsyncMock) as mock_whisper:
        mock_whisper.return_value = STTTranscription("local text", provider="faster-whisper", model="small.en")

        res = await svc.transcribe(VALID_WEBM, format_hint="webm")

        mock_groq.assert_not_called()
        mock_whisper.assert_called_once()
        assert res.provider == "faster-whisper"


@pytest.mark.asyncio
async def test_groq_used_only_when_all_three_opt_ins_present(monkeypatch):
    """When key exists, GROQ_STT_ENABLED=true, and JARVIS_CLOUD_USE_ENABLED=true, Groq is used."""
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_test_key_12345")
    monkeypatch.setenv("GROQ_STT_ENABLED", "true")
    monkeypatch.setenv("JARVIS_CLOUD_USE_ENABLED", "true")

    svc = LocalVoiceService.get_instance()
    with patch.object(svc, "transcribe_groq", new_callable=AsyncMock) as mock_groq, \
         patch.object(svc, "_transcribe_local_whisper", new_callable=AsyncMock) as mock_whisper:
        mock_groq.return_value = STTTranscription("cloud text", provider="groq", model="whisper-large-v3-turbo")

        res = await svc.transcribe(VALID_WEBM, format_hint="webm")

        mock_groq.assert_called_once()
        mock_whisper.assert_not_called()
        assert res.provider == "groq"


@pytest.mark.asyncio
async def test_preserves_both_cloud_and_local_errors_on_fallback_failure(monkeypatch):
    """When Groq fails and local fallback also fails, both errors must be present in exception."""
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_test_key_12345")
    monkeypatch.setenv("GROQ_STT_ENABLED", "true")
    monkeypatch.setenv("JARVIS_CLOUD_USE_ENABLED", "true")

    svc = LocalVoiceService.get_instance()
    with patch.object(svc, "transcribe_groq", new_callable=AsyncMock) as mock_groq, \
         patch.object(svc, "_transcribe_local_whisper", new_callable=AsyncMock) as mock_whisper:
        mock_groq.side_effect = RuntimeError("Groq HTTP 429 quota exhausted")
        mock_whisper.side_effect = RuntimeError("CUDA out of memory in faster-whisper")

        with pytest.raises(RuntimeError) as exc_info:
            await svc.transcribe(VALID_WEBM, format_hint="webm")

        err_msg = str(exc_info.value)
        assert "Groq HTTP 429 quota exhausted" in err_msg, "Cloud error must be preserved in exception"
        assert "CUDA out of memory in faster-whisper" in err_msg, "Local fallback error must NOT be hidden"

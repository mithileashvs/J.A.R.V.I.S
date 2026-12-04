"""
Tests for J.A.R.V.I.S. Cloud Voice Pipeline (Groq STT + Gemini TTS + Piper Fallback).

Validates:
1. Groq Speech-to-Text with actual synthesized audio (whisper-large-v3-turbo)
2. Groq error handling (invalid key, missing key, HTTP 429 quota)
3. Gemini Text-to-Speech synthesis and response parsing (gemini-3.8-flash-lite-tts)
4. Gemini quota error (HTTP 429) enters cooldown and triggers automatic Piper fallback
5. No repeated API retries during quota cooldown
6. Complete microphone-to-speaker conversation over WebSocket /ws/conversation
7. Clear error broadcast when Groq STT fails
8. Text chat (/chat) preservation
"""
import asyncio
import base64
import os
import time
from unittest.mock import AsyncMock, MagicMock, patch
import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.voice.local_voice_service import LocalVoiceService, is_stop_phrase


@pytest.fixture(scope="module")
def voice_service():
    svc = LocalVoiceService.get_instance()
    asyncio.run(svc.initialize())
    return svc


class TestGroqSpeechToText:
    """Validates Groq STT integration with whisper-large-v3-turbo."""

    @pytest.mark.asyncio
    async def test_groq_stt_with_actual_audio(self, voice_service):
        if os.getenv("JARVIS_ALLOW_LIVE_CLOUD_TESTS", "false").lower() not in ("true", "1", "yes"):
            pytest.skip("Skipped: live cloud STT test requires explicit JARVIS_ALLOW_LIVE_CLOUD_TESTS=true")
        groq_key = os.getenv("GROQ_API_KEY", "").strip()
        if not groq_key:
            pytest.skip("GROQ_API_KEY not configured in environment")

        # Synthesize actual audio with Piper to feed to Groq STT
        chunks = await voice_service._synthesize_piper("Hello from Jarvis diagnostics.")
        assert len(chunks) > 0
        _, wav_bytes = chunks[0]
        assert len(wav_bytes) > 1000

        # Transcribe with Groq STT
        transcript = await voice_service.transcribe_groq(wav_bytes, format_hint="wav")
        assert len(transcript) > 0
        assert any(w in transcript.lower() for w in ["hello", "jarvis", "diagnostic"])

    @pytest.mark.asyncio
    async def test_groq_stt_missing_api_key(self, voice_service):
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            with pytest.raises(ValueError, match="GROQ_API_KEY is not configured"):
                await voice_service.transcribe_groq(b"dummy_audio_bytes" * 20, format_hint="wav")

    @pytest.mark.asyncio
    async def test_groq_stt_invalid_api_key(self, voice_service):
        mock_401 = MagicMock()
        mock_401.status_code = 401
        mock_401.text = "Unauthorized: Invalid API key"
        with patch.dict(os.environ, {"GROQ_API_KEY": "gsk_invalid_test_key_12345"}), \
             patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_401)):
            with pytest.raises(PermissionError, match="Groq authentication failed"):
                await voice_service.transcribe_groq(b"RIFF\x00\x01\x00\x00WAVEfmt " + b"\x00" * 200, format_hint="wav")

    @pytest.mark.asyncio
    async def test_groq_stt_quota_error(self, voice_service):
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.text = "Rate limit exceeded"

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp):
            with pytest.raises(RuntimeError, match="quota/rate limit exceeded"):
                await voice_service.transcribe_groq(b"RIFF" + b"\x00" * 200, format_hint="wav")

    @pytest.mark.asyncio
    async def test_groq_stt_empty_audio_returns_empty_string(self, voice_service):
        res = await voice_service.transcribe_groq(b"", format_hint="wav")
        assert res == ""


class TestGeminiTextToSpeechAndPiperFallback:
    """Validates Gemini TTS and automatic Piper fallback mechanics."""

    @pytest.mark.asyncio
    async def test_gemini_tts_missing_key_falls_back_to_piper(self, voice_service):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            # Clear any active cooldown
            voice_service._gemini_quota_cooldown_until = 0.0
            chunks = await voice_service.synthesize("Status check complete.")
            assert len(chunks) >= 1
            sentence, wav_bytes = chunks[0]
            assert "status check complete" in sentence.lower()
            assert wav_bytes[:4] == b"RIFF"
            assert wav_bytes[8:12] == b"WAVE"

    @pytest.mark.asyncio
    async def test_gemini_tts_success_simulation(self, voice_service):
        # Create a valid WAV chunk to simulate Gemini response
        piper_chunks = await voice_service._synthesize_piper("Operational.")
        sample_wav = piper_chunks[0][1]
        sample_b64 = base64.b64encode(sample_wav).decode("ascii")

        mock_gemini_resp = MagicMock()
        mock_gemini_resp.status_code = 200
        mock_gemini_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": "audio/wav",
                                    "data": sample_b64,
                                }
                            }
                        ]
                    }
                }
            ]
        }

        with patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaSyTestMockKey"}):
            voice_service._gemini_quota_cooldown_until = 0.0
            with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_gemini_resp):
                chunks = await voice_service.synthesize_gemini("Operational.")
                assert chunks is not None
                assert len(chunks) == 1
                sentence, wav = chunks[0]
                assert "operational" in sentence.lower()
                assert wav.startswith(b"RIFF")

    @pytest.mark.asyncio
    async def test_gemini_tts_quota_429_triggers_cooldown_and_piper_fallback(self, voice_service):
        """When Gemini returns HTTP 429, it must enter cooldown and immediately use Piper."""
        mock_429 = MagicMock()
        mock_429.status_code = 429
        mock_429.text = '{"error": {"code": 429, "message": "Resource has been exhausted (e.g. check quota)."}}'

        with patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaSyTestQuotaKey", "TTS_ENGINE": "gemini"}):
            voice_service._gemini_quota_cooldown_until = 0.0

            with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_429) as mock_post:
                chunks = await voice_service.synthesize("Quota fallback test.")
                # Assert fallback to Piper succeeded
                assert len(chunks) >= 1
                assert chunks[0][1].startswith(b"RIFF")

                # Assert quota cooldown was activated (300s window)
                assert voice_service._gemini_quota_cooldown_until > time.time() + 250.0

                # Crucial check: verify that a second call during cooldown DOES NOT call Gemini again
                call_count_before = mock_post.call_count
                chunks2 = await voice_service.synthesize("Second sentence during cooldown.")
                assert len(chunks2) >= 1
                assert mock_post.call_count == call_count_before, "Gemini API was called during active quota cooldown!"


class TestWebSocketConversationEndToEnd:
    """Validates the full WebSocket /ws/conversation flow."""

    @pytest.fixture
    def client(self):
        return TestClient(app)

    def test_websocket_stt_failure_broadcasts_clear_error(self, client):
        """If Groq STT fails, display a clear error rather than pretending transcription succeeded."""
        with client.websocket_connect("/ws/conversation") as ws:
            ws.receive_json()  # connected frame
            ws.send_json({"type": "voice_start"})
            ws.receive_json()  # listening frame

            # Send voice audio with invalid Groq key (explicit cloud STT opt-in) to trigger failure
            with patch.dict(os.environ, {
                "GROQ_API_KEY": "gsk_invalid_test_key_forces_failure",
                "GROQ_STT_ENABLED": "true",
                "JARVIS_CLOUD_USE_ENABLED": "true",
            }):
                ws.send_json({
                    "type": "voice_audio",
                    "audio": base64.b64encode(b"RIFF\x00\x02\x00\x00WAVEfmt " + b"\x00" * 300).decode("ascii"),
                    "format": "wav",
                })

                # Expect thinking frame first
                msg1 = ws.receive_json()
                assert msg1.get("type") == "voice_state"
                assert msg1.get("state") == "thinking"

                # Expect voice_error frame with clear detail!
                msg2 = ws.receive_json()
                assert msg2.get("type") == "voice_error"
                assert "error" in msg2
                assert "Speech recognition failed" in msg2["error"]

                # Expect state transition to idle
                msg3 = ws.receive_json()
                assert msg3.get("type") == "voice_state"
                assert msg3.get("state") == "idle"

    def test_complete_conversation_with_groq_and_piper_or_gemini(self, client):
        """Simulate a full conversational turn from microphone to TTS chunks without requiring live cloud keys."""
        # Synthesize real question audio locally
        svc = LocalVoiceService.get_instance()
        synth_chunks = asyncio.run(svc._synthesize_piper("System status."))
        audio_b64 = svc.wav_to_base64(synth_chunks[0][1])

        with patch.dict(os.environ, {"GROQ_STT_ENABLED": "false", "JARVIS_CLOUD_USE_ENABLED": "false"}), \
             patch("app.pipeline.ask_ollama", return_value="System operational."), \
             patch("app.ai.llm_orchestrator.stream_llm_tokens", side_effect=lambda *a, **kw: iter(["System ", "operational."])), \
             client.websocket_connect("/ws/conversation") as ws:
            ws.receive_json()  # connected frame
            ws.send_json({"type": "voice_start"})
            ws.receive_json()  # listening

            ws.send_json({
                "type": "voice_audio",
                "audio": audio_b64,
                "format": "wav",
            })

            msg_thinking = ws.receive_json()
            assert msg_thinking.get("state") == "thinking"

            # Collect response frames
            received_types = []
            audio_chunks = []
            for _ in range(25):
                msg = ws.receive_json()
                mtype = msg.get("type")
                received_types.append(mtype)
                if mtype == "voice_audio_chunk":
                    audio_chunks.append(msg)
                if mtype == "voice_state" and msg.get("state") == "listening" and len(audio_chunks) > 0:
                    break

            assert "voice_transcript" in received_types
            assert "voice_state" in received_types
            assert len(audio_chunks) >= 1
            # Verify audio chunk contains valid base64 audio
            chunk_bytes = base64.b64decode(audio_chunks[0]["audio"])
            assert chunk_bytes.startswith(b"RIFF")


class TestTextChatPreservation:
    """Verifies that existing text chat endpoint /chat remains intact."""

    def test_chat_endpoint(self):
        with patch("app.pipeline.ask_ollama", return_value="pong"):
            with TestClient(app) as client:
                resp = client.post("/chat", json={"message": "ping"})
                assert resp.status_code == 200
                data = resp.json()
                assert "response" in data
                assert len(data["response"]) > 0

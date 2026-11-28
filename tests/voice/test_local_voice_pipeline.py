"""
Tests for J.A.R.V.I.S. Local Voice Pipeline.
Validates:
1. LocalVoiceService initialization (faster-whisper + Piper TTS)
2. Text cleaning and speech synthesis
3. Audio transcription from synthesized audio
4. Interruption and stop-phrase detection
5. Utterance lifecycle and cancellation
6. REST endpoints (/api/voice/synthesize, /api/voice/transcribe, /status)
7. WebSocket conversation protocol (/ws/conversation)
"""
import asyncio
import base64
import json
import os
import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.voice.local_voice_service import LocalVoiceService, is_stop_phrase
from app.main import app


@pytest.fixture(scope="module")
def voice_service():
    """Returns initialized LocalVoiceService instance."""
    svc = LocalVoiceService.get_instance()
    ready = asyncio.run(svc.initialize())
    return svc


class TestLocalVoiceServiceUnit:
    """Unit tests for LocalVoiceService logic."""

    def test_singleton_pattern(self):
        s1 = LocalVoiceService.get_instance()
        s2 = LocalVoiceService.get_instance()
        assert s1 is s2

    def test_clean_text_for_speech(self, voice_service):
        raw = "```python\nprint('hello')\n```\nHere is **bold** text and [a link](http://example.com) with #hashtag."
        cleaned = voice_service.clean_text_for_speech(raw)
        assert "```" not in cleaned
        assert "**" not in cleaned
        assert "http://" not in cleaned
        assert "bold text" in cleaned

    def test_stop_phrases(self, voice_service):
        assert voice_service.is_stop_phrase("stop")
        assert voice_service.is_stop_phrase("jarvis stop")
        assert voice_service.is_stop_phrase("cancel")
        assert voice_service.is_stop_phrase("be quiet")
        assert voice_service.is_stop_phrase("shut up")
        assert not voice_service.is_stop_phrase("What is the weather today?")
        assert not voice_service.is_stop_phrase("Can you stop the server from restarting?")

    def test_turn_lifecycle_and_cancellation(self, voice_service):
        u_id = voice_service.start_turn()
        assert voice_service.is_active_turn(u_id)
        assert not voice_service.is_cancelled(u_id)

        voice_service.cancel_current_turn()
        assert voice_service.is_cancelled(u_id)
        assert not voice_service.is_active_turn(u_id)

    @pytest.mark.asyncio
    async def test_piper_synthesis(self, voice_service):
        if not voice_service.is_ready:
            pytest.skip("Piper model not initialized")

        chunks = await voice_service.synthesize("System is operational.")
        assert len(chunks) >= 1
        sentence, wav_bytes = chunks[0]
        assert "operational" in sentence.lower()
        # Validate RIFF / WAVE header
        assert wav_bytes[:4] == b"RIFF"
        assert wav_bytes[8:12] == b"WAVE"

    @pytest.mark.asyncio
    async def test_whisper_transcription(self, voice_service):
        if not voice_service.is_ready:
            pytest.skip("Voice models not initialized")

        # Synthesize a known phrase to WAV bytes
        chunks = await voice_service.synthesize("Hello world")
        assert len(chunks) > 0
        _, wav_bytes = chunks[0]

        # Transcribe back with Whisper
        transcript = await voice_service.transcribe(wav_bytes, format_hint="wav")
        assert len(transcript) > 0
        assert "hello" in transcript.lower() or "world" in transcript.lower()


class TestLocalVoiceRESTEndpoints:
    """Tests for FastAPI REST endpoints supporting local voice."""

    @pytest.fixture
    def client(self):
        return TestClient(app)

    def test_status_endpoint_reports_local_voice(self, client):
        resp = client.get("/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("livekit") == "removed (local voice active)"
        assert "voice_ready" in data
        assert "voice_stage" in data

    def test_voice_synthesize_endpoint(self, client):
        resp = client.post("/api/voice/synthesize", json={"text": "All parameters normal."})
        assert resp.status_code == 200
        data = resp.json()
        assert "chunks" in data
        assert len(data["chunks"]) >= 1
        chunk = data["chunks"][0]
        assert "audio" in chunk
        assert data["sample_rate"] == 22050

    def test_voice_transcribe_endpoint(self, client):
        # Generate an audio clip using synthesize
        synth_resp = client.post("/api/voice/synthesize", json={"text": "Jarvis diagnostics."})
        assert synth_resp.status_code == 200
        synth_data = synth_resp.json()
        audio_b64 = synth_data["chunks"][0]["audio"]

        # Post json base64 to transcribe endpoint
        trans_resp = client.post(
            "/api/voice/transcribe",
            json={"audio": audio_b64, "format": "wav"},
        )
        assert trans_resp.status_code == 200
        tdata = trans_resp.json()
        assert "text" in tdata
        assert "jarvis" in tdata["text"].lower() or "diagnostic" in tdata["text"].lower()


class TestLocalVoiceWebSocket:
    """Tests for WebSocket /ws/conversation protocol."""

    @pytest.fixture
    def client(self):
        return TestClient(app)

    def test_websocket_voice_start_and_cancel(self, client):
        with client.websocket_connect("/ws/conversation") as ws:
            # First message is connection welcome
            conn_msg = ws.receive_json()
            assert conn_msg.get("type") == "connected"

            # Voice start
            ws.send_json({"type": "voice_start"})
            msg = ws.receive_json()
            assert msg.get("type") == "voice_state"
            assert msg.get("state") == "listening"

            # Voice cancel
            ws.send_json({"type": "voice_cancel"})
            msg2 = ws.receive_json()
            assert msg2.get("type") == "voice_state"
            assert msg2.get("state") == "idle"

    def test_websocket_voice_audio_processing(self, client):
        # Generate audio payload
        svc = LocalVoiceService.get_instance()
        chunks = asyncio.run(svc.synthesize("What time is it?"))
        assert len(chunks) > 0
        audio_b64 = svc.wav_to_base64(chunks[0][1])

        with client.websocket_connect("/ws/conversation") as ws:
            # Read initial welcome frame
            conn_msg = ws.receive_json()
            assert conn_msg.get("type") == "connected"

            # Send voice_start
            ws.send_json({"type": "voice_start"})
            state_msg = ws.receive_json()
            assert state_msg.get("type") == "voice_state"
            assert state_msg.get("state") == "listening"

            # Send voice audio frame
            ws.send_json({
                "type": "voice_audio",
                "audio": audio_b64,
                "format": "wav",
            })

            # Expect voice_state: thinking
            msg_thinking = ws.receive_json()
            assert msg_thinking.get("type") == "voice_state"
            assert msg_thinking.get("state") == "thinking"

            # Collect incoming frames until we see speaking and audio chunk
            received_types = []
            audio_chunks_received = 0
            
            # Read messages with timeout protection
            for _ in range(8):
                msg = ws.receive_json()
                mtype = msg.get("type")
                received_types.append(mtype)
                if mtype == "voice_audio_chunk":
                    audio_chunks_received += 1
                    assert "audio" in msg
                if mtype == "voice_state" and msg.get("state") == "listening" and "voice_audio_chunk" in received_types:
                    break

            assert "voice_transcript" in received_types
            assert "voice_state" in received_types
            assert audio_chunks_received >= 1

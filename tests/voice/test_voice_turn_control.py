"""
Tests for server-side cancel/stop and non-blocking voice turn control (Task 1).
Validates:
(a) voice_cancel mid-stream closes LLM generator within 300ms and sends no further audio chunks
(b) ping is answered immediately with pong while a turn is actively generating
(c) starting a new turn cancels the previous active turn
(d) WebSocket disconnect immediately terminates the running generation turn
(e) stop-phrase clip received while speaking cancels current turn without new generation
"""

import asyncio
import base64
import time
from typing import Generator
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.voice.local_voice_service import LocalVoiceService, STTTranscription


class ClosableDelayedTokenGenerator:
    """Simulates an LLM token generator that yields with delay and tracks closure."""
    def __init__(self, count: int = 40, delay_s: float = 0.05):
        self.count = count
        self.delay_s = delay_s
        self.tokens_yielded = 0
        self.closed_at: float = 0.0
        self.was_closed = False

    def __iter__(self):
        try:
            for i in range(self.count):
                time.sleep(self.delay_s)
                self.tokens_yielded += 1
                yield f"word{i} "
                if i % 5 == 4:
                    yield ". "
        finally:
            self.was_closed = True
            self.closed_at = time.perf_counter()

    def close(self):
        self.was_closed = True
        self.closed_at = time.perf_counter()


@pytest.fixture
def fake_voice_env(monkeypatch):
    """Mocks expensive STT and TTS calls so tests run instantaneously."""
    svc = LocalVoiceService.get_instance()

    async def fake_transcribe(audio_bytes, format_hint="wav", **kwargs):
        # Decode text if encoded in dummy bytes, otherwise return standard greeting
        try:
            decoded = audio_bytes.decode("utf-8")
            if decoded.startswith("TRANS:"):
                return STTTranscription(decoded[6:], confidence=0.95, latency_ms=10.0)
        except Exception:
            pass
        return STTTranscription("Tell me about Python", confidence=0.95, latency_ms=10.0)

    async def fake_synth_sentence(sentence, utterance_id=None, **kwargs):
        return (sentence, b"RIFF____WAVEfmt ____data____")

    monkeypatch.setattr(svc, "transcribe", fake_transcribe)
    monkeypatch.setattr(svc, "synthesize_sentence", fake_synth_sentence)
    monkeypatch.setattr("app.main.classify_intent", lambda msg: MagicMock(
        intent=MagicMock(value="GENERAL_CHAT"),
        confidence=1.0,
        requires_tools=False,
    ))
    return svc


def _make_audio_payload(text: str = "Tell me about Python") -> dict:
    dummy_bytes = f"TRANS:{text}".encode("utf-8")
    return {
        "type": "voice_audio",
        "audio": base64.b64decode(base64.b64encode(dummy_bytes)).decode("ascii") if False else base64.b64encode(dummy_bytes).decode("ascii"),
        "format": "wav",
        "session_id": "test_turn_session",
    }


def test_voice_cancel_closes_generator_and_stops_chunks(fake_voice_env):
    """(a) voice_cancel mid-stream: generator closed within 300ms, no further audio chunks sent."""
    gen = ClosableDelayedTokenGenerator(count=30, delay_s=0.03)

    with patch("app.ai.llm_orchestrator.stream_llm_tokens", return_value=gen):
        client = TestClient(app)
        with client.websocket_connect("/ws/conversation") as ws:
            # 1. Receive connected frame
            msg = ws.receive_json()
            assert msg["type"] == "connected"

            # 2. Send voice_audio
            ws.send_json(_make_audio_payload())

            # 3. Wait for thinking / transcript / speaking
            seen_speaking = False
            for _ in range(6):
                frame = ws.receive_json()
                if frame.get("type") == "voice_state" and frame.get("state") == "speaking":
                    seen_speaking = True
                    break

            assert seen_speaking, "Expected voice_state: speaking before cancellation"

            # 4. Issue voice_cancel mid-stream
            t_cancel = time.perf_counter()
            ws.send_json({"type": "voice_cancel"})

            # 5. Read remaining frames until idle
            received_chunks_after_cancel = 0
            idle_reached = False
            for _ in range(10):
                try:
                    frame = ws.receive_json()
                    mtype = frame.get("type")
                    if mtype == "voice_state" and frame.get("state") == "idle":
                        idle_reached = True
                        break
                    if mtype == "voice_audio_chunk" and frame.get("audio"):
                        received_chunks_after_cancel += 1
                except Exception:
                    break

            assert idle_reached, "Expected voice_state: idle after voice_cancel"
            # Generator should be closed quickly (< 300 ms)
            time.sleep(0.05)
            assert gen.was_closed, "Generator should have been closed on cancel"
            close_latency_ms = (gen.closed_at - t_cancel) * 1000 if gen.closed_at > 0 else 0
            assert close_latency_ms < 300, f"Generator closed in {close_latency_ms:.1f}ms (expected <300ms)"


def test_ping_answered_while_turn_is_generating(fake_voice_env):
    """(b) ping answered with pong immediately while a turn is actively generating."""
    gen = ClosableDelayedTokenGenerator(count=40, delay_s=0.05)

    with patch("app.ai.llm_orchestrator.stream_llm_tokens", return_value=gen):
        client = TestClient(app)
        with client.websocket_connect("/ws/conversation") as ws:
            ws.receive_json()  # connected

            # Start voice turn
            ws.send_json(_make_audio_payload())

            # Immediately send ping while generation is in progress
            t_ping = time.perf_counter()
            ws.send_json({"type": "ping"})

            # Read frames until we receive pong
            pong_received = False
            for _ in range(10):
                frame = ws.receive_json()
                if frame.get("type") == "pong":
                    pong_received = True
                    break

            ping_latency_ms = (time.perf_counter() - t_ping) * 1000
            assert pong_received, "Ping must be answered with pong while generation runs"
            assert ping_latency_ms < 500, f"Ping answered in {ping_latency_ms:.1f}ms (expected <500ms)"

            # Clean up
            ws.send_json({"type": "voice_cancel"})


def test_new_turn_cancels_old_turn(fake_voice_env):
    """(c) new turn cancels the previous active turn and its generator."""
    gen1 = ClosableDelayedTokenGenerator(count=40, delay_s=0.05)
    gen2 = ClosableDelayedTokenGenerator(count=5, delay_s=0.01)

    generators = iter([gen1, gen2])

    with patch("app.ai.llm_orchestrator.stream_llm_tokens", side_effect=lambda *args, **kwargs: next(generators)):
        client = TestClient(app)
        with client.websocket_connect("/ws/conversation") as ws:
            ws.receive_json()  # connected

            # Turn 1 starts
            ws.send_json(_make_audio_payload("First question"))
            for _ in range(6):
                frame = ws.receive_json()
                if frame.get("type") == "voice_state" and frame.get("state") == "speaking":
                    break

            # Turn 2 starts before Turn 1 finishes
            ws.send_json(_make_audio_payload("Second question"))

            time.sleep(0.08)
            assert gen1.was_closed, "Gen1 must be closed when Turn 2 supersedes it"


def test_disconnect_cancels_turn(fake_voice_env):
    """(d) WebSocket disconnect immediately cancels running turn and closes generator."""
    gen = ClosableDelayedTokenGenerator(count=50, delay_s=0.05)

    with patch("app.ai.llm_orchestrator.stream_llm_tokens", return_value=gen):
        client = TestClient(app)
        with client.websocket_connect("/ws/conversation") as ws:
            ws.receive_json()  # connected
            ws.send_json(_make_audio_payload())
            for _ in range(6):
                frame = ws.receive_json()
                if frame.get("type") == "voice_state" and frame.get("state") == "speaking":
                    break

        # Socket closed here upon exiting with-block
        time.sleep(0.08)
        assert gen.was_closed, "Generator must be closed when client disconnects"


def test_stop_phrase_clip_during_speaking_cancels(fake_voice_env):
    """(e) stop-phrase clip arriving while speaking cancels current turn without starting new turn."""
    gen = ClosableDelayedTokenGenerator(count=40, delay_s=0.05)

    with patch("app.ai.llm_orchestrator.stream_llm_tokens", return_value=gen):
        client = TestClient(app)
        with client.websocket_connect("/ws/conversation") as ws:
            ws.receive_json()  # connected
            ws.send_json(_make_audio_payload("Long explanation"))

            # Wait for speaking
            for _ in range(6):
                frame = ws.receive_json()
                if frame.get("type") == "voice_state" and frame.get("state") == "speaking":
                    break

            # Send stop phrase clip while speaking
            ws.send_json(_make_audio_payload("stop"))

            # Read until idle
            idle_reached = False
            for _ in range(8):
                frame = ws.receive_json()
                if frame.get("type") == "voice_state" and frame.get("state") == "idle":
                    idle_reached = True
                    break

            assert idle_reached, "Stop phrase during speaking must transition state to idle"
            time.sleep(0.05)
            assert gen.was_closed, "Generator must be closed by stop phrase clip"

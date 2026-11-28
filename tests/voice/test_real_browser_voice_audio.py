"""
tests/voice/test_real_browser_voice_audio.py - Real Browser Format Audio Regression Tests.

Validates the full browser audio ingestion path (WebM/Opus at 48kHz/16kHz, mono/stereo,
pauses, short/long utterances, volume variations, silence) through LocalVoiceService
and WebSocket /ws/conversation.
"""

import io
import wave
import base64
import asyncio
import pytest
import numpy as np
import av
from fastapi.testclient import TestClient

from app.main import app
from app.voice.local_voice_service import LocalVoiceService


def pcm_to_webm_opus(
    pcm_bytes: bytes,
    in_rate: int = 22050,
    out_rate: int = 48000,
    channels: int = 1,
) -> bytes:
    """
    Encode raw 16-bit PCM bytes into real WebM/Opus container matching browser MediaRecorder.
    Resamples in_rate -> out_rate (e.g. 22050 Hz -> 48000 Hz) using PyAV AudioResampler.
    """
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)

    # Resample to target Opus rate (48000 or 16000)
    if in_rate != out_rate:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=out_rate)
        chunk_size = in_rate // 10
        resampled_chunks = []
        for offset in range(0, len(samples), chunk_size):
            chunk = samples[offset:offset + chunk_size]
            aframe = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
            aframe.sample_rate = in_rate
            for rf in resampler.resample(aframe):
                resampled_chunks.append(rf.to_ndarray().flatten())
        for rf in resampler.resample(None):
            resampled_chunks.append(rf.to_ndarray().flatten())
        if resampled_chunks:
            samples = np.concatenate(resampled_chunks)
        else:
            samples = np.zeros(0, dtype=np.int16)

    if channels == 2:
        samples = np.column_stack((samples, samples)).reshape(-1)

    out_buf = io.BytesIO()
    container = av.open(out_buf, mode="w", format="webm")
    stream = container.add_stream("opus", rate=out_rate)
    stream.layout = "stereo" if channels == 2 else "mono"

    frame_samples = 960 * (out_rate // 16000)
    step = frame_samples * channels

    for offset in range(0, len(samples), step):
        chunk = samples[offset:offset + step]
        if len(chunk) < step:
            chunk = np.pad(chunk, (0, step - len(chunk)))
        aframe = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="stereo" if channels == 2 else "mono")
        aframe.sample_rate = out_rate
        for packet in stream.encode(aframe):
            container.mux(packet)

    for packet in stream.encode():
        container.mux(packet)
    container.close()
    return out_buf.getvalue()


async def get_synth_pcm(phrase: str) -> tuple[bytes, int]:
    """Synthesize phrase using Piper and extract raw PCM + sample rate."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()
    chunks = await v_svc._synthesize_piper(phrase)
    assert len(chunks) > 0, f"Piper synthesis failed for: {phrase}"
    _, wav_bytes = chunks[0]

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        rate = wf.getframerate()
        pcm_raw = wf.readframes(wf.getnframes())
    return pcm_raw, rate


@pytest.fixture(scope="module")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.mark.asyncio
async def test_case_a_short_command_1_5s():
    """Case (a): 1.5s short command 'What time is it?' encoded as WebM/Opus at 48kHz."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()

    pcm_raw, rate = await get_synth_pcm("What time is it?")
    webm_bytes = pcm_to_webm_opus(pcm_raw, in_rate=rate, out_rate=48000, channels=1)

    res = await v_svc._transcribe_local_whisper(webm_bytes, format_hint="webm")
    text = str(res).lower()
    assert "time" in text, f"Expected 'time' in transcript, got: {text!r}"
    assert "invalid" not in text
    assert res.confidence is not None and res.confidence > 0.4


@pytest.mark.asyncio
async def test_case_b_long_command_12s():
    """Case (b): 12s long multi-sentence command encoded as WebM/Opus at 48kHz."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()

    long_prompt = (
        "Please provide a comprehensive status report on system diagnostics, "
        "memory allocation, and active background services across the workstation."
    )
    pcm_raw, rate = await get_synth_pcm(long_prompt)
    webm_bytes = pcm_to_webm_opus(pcm_raw, in_rate=rate, out_rate=48000, channels=1)

    res = await v_svc._transcribe_local_whisper(webm_bytes, format_hint="webm")
    text = str(res).lower()
    assert len(text) > 20, f"Expected substantial transcript, got: {text!r}"
    assert "report" in text or "system" in text or "status" in text
    assert "invalid" not in text
    assert res.duration_s > 4.0


@pytest.mark.asyncio
async def test_case_c_pauses_0_5s_and_1_2s():
    """Case (c): Utterance with 0.5s and 1.2s embedded pauses between clauses."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()

    pcm1, rate = await get_synth_pcm("Hello Jarvis.")
    pcm2, _ = await get_synth_pcm("What time is it?")
    pause_05s = np.zeros(int(rate * 0.5), dtype=np.int16).tobytes()
    pause_12s = np.zeros(int(rate * 1.2), dtype=np.int16).tobytes()

    combined_pcm = pcm1 + pause_05s + pcm2 + pause_12s
    webm_bytes = pcm_to_webm_opus(combined_pcm, in_rate=rate, out_rate=48000, channels=1)

    res = await v_svc._transcribe_local_whisper(webm_bytes, format_hint="webm")
    text = str(res).lower()
    assert "hello" in text or "jarvis" in text or "time" in text
    assert "invalid" not in text


@pytest.mark.asyncio
async def test_case_d_near_silence_negative():
    """Case (d): Near-silence / silence must produce empty speech or discarded artifact, NEVER 'invalid'."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()

    # 1.5 seconds of near-silence with tiny noise floor
    silence_pcm = np.random.randint(-4, 5, 48000 * 2, dtype=np.int16).tobytes()
    webm_bytes = pcm_to_webm_opus(silence_pcm, in_rate=48000, out_rate=48000, channels=1)

    res = await v_svc._transcribe_local_whisper(webm_bytes, format_hint="webm")
    text = str(res).strip()
    assert "invalid" not in text.lower()


@pytest.mark.asyncio
async def test_case_e_low_volume():
    """Case (e): Low volume audio (attenuated by 90%) transcribes or clarification occurs, NEVER 'invalid'."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()

    pcm_raw, rate = await get_synth_pcm("What time is it?")
    samples = np.frombuffer(pcm_raw, dtype=np.int16)
    quiet_samples = (samples * 0.1).astype(np.int16)
    webm_bytes = pcm_to_webm_opus(quiet_samples.tobytes(), in_rate=rate, out_rate=48000, channels=1)

    res = await v_svc._transcribe_local_whisper(webm_bytes, format_hint="webm")
    text = str(res).strip()
    assert "invalid" not in text.lower()


@pytest.mark.asyncio
async def test_case_f_48khz_vs_16khz():
    """Case (f): Compare 48kHz browser standard vs 16kHz native rate."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()

    pcm_raw, rate = await get_synth_pcm("What time is it?")
    webm_48k = pcm_to_webm_opus(pcm_raw, in_rate=rate, out_rate=48000, channels=1)
    webm_16k = pcm_to_webm_opus(pcm_raw, in_rate=rate, out_rate=16000, channels=1)

    res_48k = await v_svc._transcribe_local_whisper(webm_48k, format_hint="webm")
    res_16k = await v_svc._transcribe_local_whisper(webm_16k, format_hint="webm")

    assert "time" in str(res_48k).lower()
    assert "time" in str(res_16k).lower()
    assert "invalid" not in str(res_48k).lower()
    assert "invalid" not in str(res_16k).lower()


@pytest.mark.asyncio
async def test_case_g_mono_vs_stereo():
    """Case (g): Compare mono vs stereo dual-channel WebM/Opus."""
    v_svc = LocalVoiceService.get_instance()
    await v_svc.initialize()

    pcm_raw, rate = await get_synth_pcm("What time is it?")
    webm_mono = pcm_to_webm_opus(pcm_raw, in_rate=rate, out_rate=48000, channels=1)
    webm_stereo = pcm_to_webm_opus(pcm_raw, in_rate=rate, out_rate=48000, channels=2)

    res_mono = await v_svc._transcribe_local_whisper(webm_mono, format_hint="webm")
    res_stereo = await v_svc._transcribe_local_whisper(webm_stereo, format_hint="webm")

    assert "time" in str(res_mono).lower()
    assert "time" in str(res_stereo).lower()
    assert "invalid" not in str(res_mono).lower()
    assert "invalid" not in str(res_stereo).lower()


def test_websocket_real_browser_voice_turn(monkeypatch):
    """Replay real WebM/Opus audio through /ws/conversation WebSocket pipeline."""
    from unittest.mock import AsyncMock
    from app.pipeline import TurnResult, Intent

    # Mock run_turn to simulate fast LLM execution
    async def mock_run_turn(chat_req, source="voice", token_sink=None, turn_state=None):
        if token_sink:
            await token_sink("The current time is 10:00 AM.")
        return TurnResult(
            response="The current time is 10:00 AM.",
            session_id=chat_req.session_id,
            intent=Intent.GENERAL_CHAT,
            timings={"intent": "GENERAL_CHAT", "intent_confidence": 0.99},
        )

    monkeypatch.setattr("app.ws.conversation.run_turn", mock_run_turn)

    # Pre-generate 1.5s WebM audio
    v_svc = LocalVoiceService.get_instance()
    asyncio.run(v_svc.initialize())
    chunks = asyncio.run(v_svc._synthesize_piper("What time is it?"))
    with wave.open(io.BytesIO(chunks[0][1]), "rb") as wf:
        rate = wf.getframerate()
        pcm_raw = wf.readframes(wf.getnframes())
    webm_bytes = pcm_to_webm_opus(pcm_raw, in_rate=rate, out_rate=48000, channels=1)
    b64_audio = base64.b64encode(webm_bytes).decode("ascii")

    import app.config as config
    api_key = getattr(config, "API_KEY", "")

    client = TestClient(app)
    with client.websocket_connect("/ws/conversation", headers={"authorization": f"Bearer {api_key}"}) as ws:
        # Connected handshake message
        init_msg = ws.receive_json()
        assert init_msg["type"] == "connected"

        # Dispatch real browser voice packet
        ws.send_json({
            "type": "voice_audio",
            "audio": b64_audio,
            "format": "webm",
            "session_id": "test-browser-ws",
            "truncated": False,
        })

        # Collect responses
        received_types = []
        received_texts = []
        for _ in range(15):
            try:
                msg = ws.receive_json()
                received_types.append(msg.get("type"))
                if "text" in msg:
                    received_texts.append(msg.get("text"))
                if msg.get("type") in ("voice_diagnostic", "voice_error"):
                    break
                if msg.get("type") == "voice_audio_chunk" and msg.get("is_final"):
                    break
            except Exception:
                break

        assert "voice_transcript" in received_types, f"Expected voice_transcript, got: {received_types}"
        assert any("time" in t.lower() for t in received_texts), f"Expected 'time' in transcripts: {received_texts}"
        for t in received_texts:
            assert "invalid" not in t.lower()


def test_websocket_silence_friendly_reply():
    """Replay silence through /ws/conversation WebSocket pipeline asserts friendly retry, NEVER 'invalid'."""
    silence_pcm = np.zeros(48000, dtype=np.int16).tobytes()
    webm_bytes = pcm_to_webm_opus(silence_pcm, in_rate=48000, out_rate=48000, channels=1)
    b64_audio = base64.b64encode(webm_bytes).decode("ascii")

    import app.config as config
    api_key = getattr(config, "API_KEY", "")

    client = TestClient(app)
    with client.websocket_connect("/ws/conversation", headers={"authorization": f"Bearer {api_key}"}) as ws:
        init_msg = ws.receive_json()
        assert init_msg["type"] == "connected"

        ws.send_json({
            "type": "voice_audio",
            "audio": b64_audio,
            "format": "webm",
            "session_id": "test-silence-ws",
            "truncated": False,
        })

        received = []
        for _ in range(6):
            try:
                msg = ws.receive_json()
                received.append(msg)
                if msg.get("type") == "voice_state" and msg.get("state") in ("listening", "idle"):
                    break
            except Exception:
                break

        transcript_msgs = [m for m in received if m.get("type") == "voice_transcript"]
        state_msgs = [m for m in received if m.get("type") == "voice_state"]

        assert len(transcript_msgs) > 0 or len(state_msgs) > 0
        all_text = " ".join(str(m) for m in received).lower()
        assert "invalid" not in all_text

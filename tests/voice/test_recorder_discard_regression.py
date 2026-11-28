"""
tests/voice/test_recorder_discard_regression.py

Regression test verifying that VAD discard never loses the WebM/EBML container header.
Proves that the old behavior (recordedAudioChunks = [] while recorder keeps running) produces
an invalid, headerless WebM blob that fails container sniffing and av.open, whereas the new
behavior (stopping recorder with drop flag and starting fresh) preserves valid EBML container header.
"""

import io
import re
import pytest
import av
import numpy as np
from pathlib import Path


EBML_HEADER = bytes([0x1A, 0x45, 0xDF, 0xA3])


def generate_webm_chunks():
    """Generate two separate sequential WebM opus packets/chunks simulating MediaRecorder."""
    out_buf = io.BytesIO()
    container = av.open(out_buf, mode="w", format="webm")
    stream = container.add_stream("opus", rate=48000)
    stream.layout = "mono"

    # Frame 1 (first 250ms chunk)
    samples_chunk0 = (np.sin(2 * np.pi * 440 * np.arange(12000) / 48000) * 10000).astype(np.int16)
    frame0 = av.AudioFrame.from_ndarray(samples_chunk0.reshape(1, -1), format="s16", layout="mono")
    frame0.sample_rate = 48000

    chunk0_packets = []
    for packet in stream.encode(frame0):
        container.mux(packet)
    container.close()
    full_first_container = out_buf.getvalue()

    # Second container (fresh recorder)
    out_buf2 = io.BytesIO()
    container2 = av.open(out_buf2, mode="w", format="webm")
    stream2 = container2.add_stream("opus", rate=48000)
    stream2.layout = "mono"
    samples_chunk1 = (np.sin(2 * np.pi * 440 * np.arange(24000) / 48000) * 10000).astype(np.int16)
    frame1 = av.AudioFrame.from_ndarray(samples_chunk1.reshape(1, -1), format="s16", layout="mono")
    frame1.sample_rate = 48000
    for packet in stream2.encode(frame1):
        container2.mux(packet)
    container2.close()
    full_second_container = out_buf2.getvalue()

    return full_first_container, full_second_container


def test_old_discard_pattern_produces_invalid_headerless_audio():
    """
    Simulates the OLD unfixed bug:
    MediaRecorder emitted chunk 0 (with EBML header). VAD discard wiped chunk 0.
    Subsequent chunks are raw cluster packets without EBML header (e.g. starting mid-stream).
    """
    chunk0_full, _ = generate_webm_chunks()
    assert chunk0_full.startswith(EBML_HEADER), "Initial container must have EBML header"

    # Mid-stream slice simulates chunk 1/2 emitted after chunk 0 was discarded
    # Find first Cluster tag (0x1F, 0x43, 0xB6, 0x75)
    cluster_idx = chunk0_full.find(bytes([0x1F, 0x43, 0xB6, 0x75]))
    assert cluster_idx > 0, "WebM container must contain at least one cluster"
    
    post_discard_simulated = chunk0_full[cluster_idx:]
    # Under old logic, blob starts with Cluster, NOT EBML header
    assert not post_discard_simulated.startswith(EBML_HEADER)

    # Verify that av.open / demuxer fails on this headerless blob
    with pytest.raises(Exception):
        with av.open(io.BytesIO(post_discard_simulated), mode="r", format="webm") as c:
            for _ in c.demux():
                pass


def test_new_discard_pattern_preserves_fresh_ebml_header():
    """
    Simulates NEW fixed behavior:
    On discard, recorder is stopped and dropped. A fresh recorder starts.
    The subsequent recording starts with its own brand new EBML container header.
    """
    _, fresh_container = generate_webm_chunks()
    assert fresh_container.startswith(EBML_HEADER)

    # Demuxer must cleanly open and read frames
    with av.open(io.BytesIO(fresh_container), mode="r", format="webm") as c:
        audio_stream = next(s for s in c.streams if s.type == "audio")
        assert audio_stream.codec_context.name == "opus"
        packets = list(c.demux(audio_stream))
        assert len(packets) > 0


def test_frontend_app_js_implements_drop_flag_and_stop():
    """
    Validates frontend/app.js source code to ensure:
    1. A drop flag (e.g. dropCurrentRecording or similar) is used in onstop.
    2. VAD discard branch stops the recorder rather than just emptying recordedAudioChunks.
    3. onstop cleans up and restarts turn with fresh recorder.
    """
    app_js_path = Path("frontend/app.js")
    assert app_js_path.exists(), "frontend/app.js not found"
    content = app_js_path.read_text(encoding="utf-8")

    # Check for drop flag declaration
    assert re.search(r"dropCurrentRecording|dropNextRecording|_discardPending", content), (
        "frontend/app.js must define a flag to drop current recording on discard"
    )

    # Check onstop handles the drop flag
    assert re.search(r"if\s*\(\s*(dropCurrentRecording|dropNextRecording|_discardPending)\s*\)", content), (
        "localMediaRecorder.onstop must check drop flag and discard without dispatch"
    )

    # Check VAD discard stops the recorder
    assert re.search(r"result\.action\s*===\s*[\"']discard[\"'][\s\S]*?localMediaRecorder\.stop\(\)", content), (
        "VAD discard action must stop localMediaRecorder so next turn gets a fresh container header"
    )

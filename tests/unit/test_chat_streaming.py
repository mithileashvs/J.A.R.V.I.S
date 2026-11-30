"""
tests/unit/test_chat_streaming.py - Unit tests for WebSocket typed chat streaming and cancellation.
Verifies wire protocol:
- chat_text -> chat_stream_start, chat_token(s), chat_stream_end
- Fast-path immediate emission
- Cancellation via chat_cancel -> chat_stream_cancelled
- POST /chat backwards compatibility contract
"""

import time
import json
import pytest
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from main import app
from memory import init_db


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_chat_stream.db")
    monkeypatch.setenv("JARVIS_DB_PATH", test_db)
    init_db()


def _receive_chat_frame(ws, max_frames: int = 50, deadline_seconds: float = 5.0):
    """
    Receive next streaming frame, skipping broadcast message echoes and telemetry.
    Fails immediately with clear diagnostic assertions on terminal errors, auth errors,
    frame exhaustion, or wall-clock execution deadline expiration (JAR-047).
    """
    deadline = time.time() + deadline_seconds
    for _ in range(max_frames):
        if time.time() > deadline:
            pytest.fail(f"Streaming frame receive exceeded real execution deadline ({deadline_seconds}s).")
        try:
            frame = ws.receive_json()
        except Exception as e:
            pytest.fail(f"WebSocket closed or failed to receive frame: {e}")

        ftype = frame.get("type")
        if ftype in ("chat_stream_start", "chat_token", "chat_stream_end", "chat_stream_cancelled"):
            return frame
        if ftype in ("chat_error", "auth_error", "error"):
            pytest.fail(f"Server emitted terminal error frame instead of streaming frame: {frame}")
        if ftype == "auth_success":
            continue
        # Skip broadcast message echoes and telemetry up to max_frames

    pytest.fail(f"Exceeded max_frames ({max_frames}) waiting for streaming frame without receiving stream event.")


def test_token_streaming_wire_protocol():
    """Verify streamed typed chat yields chat_stream_start, chat_token chunks, and chat_stream_end."""
    client = TestClient(app)

    async def fake_stream_tokens(messages, model, max_tokens, turn_state, loop):
        tokens = ["Hello", " there!", " How", " can", " I", " assist?"]
        for t in tokens:
            if turn_state.cancel_event.is_set():
                break
            yield t

    with patch("app.pipeline._stream_tokens_async", side_effect=fake_stream_tokens):
        with client.websocket_connect("/ws/conversation") as ws:
            # 1. Handshake connect frame
            data1 = ws.receive_json()
            assert data1["type"] == "connected"

            # 2. Send chat_text
            sess_id = "test-ws-stream-1"
            ws.send_json({
                "type": "chat_text",
                "message": "hello jarvis",
                "session_id": sess_id,
            })

            # 3. Expect chat_stream_start
            start_frame = _receive_chat_frame(ws)
            assert start_frame["type"] == "chat_stream_start"
            assert start_frame["session_id"] == sess_id
            assert "trace_id" in start_frame

            # 4. Expect chat_token frames
            tokens_received = []
            while True:
                frame = _receive_chat_frame(ws)
                if frame["type"] == "chat_token":
                    tokens_received.append(frame["token"])
                    assert frame["session_id"] == sess_id
                elif frame["type"] == "chat_stream_end":
                    assert "response" in frame
                    assert "timings" in frame
                    assert "time_to_first_token_ms" in frame["timings"]
                    break

            assert len(tokens_received) > 0
            assert "".join(tokens_received) == "Hello there! How can I assist?"


def test_fast_path_streaming_emission():
    """Fast path queries emit start, token, and end without blocking or hanging."""
    client = TestClient(app)

    with client.websocket_connect("/ws/conversation") as ws:
        # Handshake
        data1 = ws.receive_json()
        assert data1["type"] == "connected"

        sess_id = "test-ws-fast-path"
        ws.send_json({
            "type": "chat_text",
            "message": "what time is it",
            "session_id": sess_id,
        })

        # Expect stream start
        start = _receive_chat_frame(ws)
        assert start["type"] == "chat_stream_start"
        assert start["session_id"] == sess_id

        # Expect token frame
        token_frame = _receive_chat_frame(ws)
        assert token_frame["type"] == "chat_token"
        assert token_frame["token"] != ""

        # Expect stream end
        end_frame = _receive_chat_frame(ws)
        assert end_frame["type"] == "chat_stream_end"
        assert end_frame["session_id"] == sess_id
        assert end_frame["response"] == token_frame["token"]
        assert "timings" in end_frame
        assert "time_to_first_token_ms" in end_frame["timings"]


def test_cancellation_via_chat_cancel():
    """Sending chat_cancel mid-stream aborts generation and emits chat_stream_cancelled."""
    client = TestClient(app)

    import asyncio
    async def slow_stream(messages, model, max_tokens, turn_state, loop):
        for i in range(20):
            if turn_state.cancel_event.is_set():
                break
            await asyncio.sleep(0.05)
            yield f"token_{i} "

    with patch("app.pipeline._stream_tokens_async", side_effect=slow_stream):
        with client.websocket_connect("/ws/conversation") as ws:
            ws.receive_json()  # connected

            sess_id = "test-ws-cancel"
            ws.send_json({
                "type": "chat_text",
                "message": "tell me a very long story",
                "session_id": sess_id,
            })

            # Wait for stream start
            start = _receive_chat_frame(ws)
            assert start["type"] == "chat_stream_start"

            # Receive at least 1 token
            tok1 = _receive_chat_frame(ws)
            assert tok1["type"] == "chat_token"

            # Send chat_cancel
            ws.send_json({
                "type": "chat_cancel",
                "session_id": sess_id,
            })

            # Expect chat_stream_cancelled
            cancelled_found = False
            for _ in range(10):
                frame = _receive_chat_frame(ws)
                if frame["type"] == "chat_stream_cancelled":
                    cancelled_found = True
                    assert frame["session_id"] == sess_id
                    assert "partial_response" in frame
                    break

            assert cancelled_found, "Expected chat_stream_cancelled frame after chat_cancel."


@pytest.mark.live_ollama
def test_post_chat_backwards_compatibility():
    """POST /chat remains 100% synchronous and backwards-compatible for curl/scripts/Android."""
    client = TestClient(app)
    resp = client.post("/chat", json={"message": "what is 2 + 2", "session_id": "test-compat-sess"})
    assert resp.status_code == 200
    data = resp.json()
    assert "response" in data
    assert "session_id" in data
    assert "timings" in data
    assert "execution_path" in data
    assert data["session_id"] == "test-compat-sess"

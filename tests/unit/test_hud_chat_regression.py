"""
tests/unit/test_hud_chat_regression.py - Regression tests for HUD chat responsiveness and auth flow.
Verifies:
(a) Real WebSocket path: auth handshake + typed chat_text with mocked LLM gets reply frame within timeout.
(b) POST /chat with bootstrap token and mocked LLM gets valid response.
(c) WebSocket voice_text message gets audio frames.
(d) Frontend static files referenced in index.html all exist and JS has no syntax or ReferenceErrors.
"""

import os
import re
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch, AsyncMock
import pytest
from fastapi.testclient import TestClient

from app.main import app, _reset_bootstrap_rate_limits
import app.config as config
from app.memory import init_db
from app.pipeline import ChatResponse
from app.conversation.turn_helpers import ExecutionPath


@pytest.fixture(autouse=True)
def setup_test_env(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_hud_regression.db")
    monkeypatch.setenv("JARVIS_DB_PATH", test_db)
    init_db()
    _reset_bootstrap_rate_limits()
    test_key = "hud_test_token_secret_12345"
    monkeypatch.setattr(config, "API_KEY", test_key)
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")
    yield
    _reset_bootstrap_rate_limits()


def _drain_until(ws, target_types, timeout_frames=20):
    """Drain frames until one of target_types is received."""
    for _ in range(timeout_frames):
        frame = ws.receive_json()
        if frame.get("type") in target_types:
            return frame
    raise TimeoutError(f"Did not receive any of {target_types} within {timeout_frames} frames")


def test_real_websocket_auth_and_typed_chat(monkeypatch):
    """(a) Real WebSocket path: auth handshake + typed message gets reply frame within timeout."""
    client = TestClient(app)

    # 1. Fetch bootstrap token
    token_resp = client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
    )
    assert token_resp.status_code == 200
    token = token_resp.json()["token"]

    async def fake_stream_tokens(messages, model, max_tokens, turn_state, loop):
        tokens = ["Good", " day.", " Systems", " operational."]
        for t in tokens:
            if turn_state.cancel_event.is_set():
                break
            yield t

    with patch("app.pipeline._stream_tokens_async", side_effect=fake_stream_tokens):
        with client.websocket_connect(
            "/ws/conversation",
            headers={"Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}
        ) as ws:
            # When requires_auth is true, server awaits the auth frame first
            ws.send_json({"type": "auth", "token": token})
            auth_frame = ws.receive_json()
            assert auth_frame["type"] == "auth_success"

            # Send chat_text
            sess_id = "test-ws-auth-session"
            ws.send_json({
                "type": "chat_text",
                "message": "hello jarvis",
                "session_id": sess_id,
                "user_id": "test_user",
            })

            # Expect chat_stream_start
            start_frame = _drain_until(ws, ("chat_stream_start",))
            assert start_frame["type"] == "chat_stream_start"
            assert start_frame["session_id"] == sess_id

            # Expect tokens and end frame
            tokens = []
            while True:
                frame = ws.receive_json()
                ftype = frame.get("type")
                if ftype == "chat_token":
                    tokens.append(frame.get("token", ""))
                elif ftype == "chat_stream_end":
                    assert "response" in frame
                    break

            full_reply = "".join(tokens)
            assert "operational" in full_reply or "Good" in full_reply


def test_post_chat_with_bootstrap_token(monkeypatch):
    """(b) POST /chat with bootstrap token and mocked LLM gets valid response."""
    client = TestClient(app)

    token_resp = client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
    )
    assert token_resp.status_code == 200
    token = token_resp.json()["token"]

    mock_resp = ChatResponse(
        response="Systems are fully operational, sir.",
        intent="general_chat",
        execution_path=ExecutionPath.STANDARD,
        session_id="test_post_chat_sess",
        timestamp=datetime.now(timezone.utc).isoformat(),
    )

    with patch("app.main.run_turn", new_callable=AsyncMock) as mock_run_turn:
        mock_run_turn.return_value = mock_resp

        res = client.post(
            "/chat",
            json={"message": "System status", "session_id": "test_post_chat_sess"},
            headers={"Authorization": f"Bearer {token}", "host": "127.0.0.1:8000"}
        )
        assert res.status_code == 200
        data = res.json()
        assert "response" in data
        assert "operational" in data["response"]


def test_real_websocket_voice_text(monkeypatch):
    """(c) WebSocket voice_text message gets audio frames."""
    client = TestClient(app)

    token_resp = client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
    )
    assert token_resp.status_code == 200
    token = token_resp.json()["token"]

    mock_resp = ChatResponse(
        response="The current time is 10:00 AM.",
        intent="system_status",
        execution_path=ExecutionPath.FAST,
        session_id="test_voice_sess",
        timestamp=datetime.now(timezone.utc).isoformat(),
    )

    fake_wav_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00"

    with patch("app.pipeline.run_turn", new_callable=AsyncMock) as mock_run_turn:
        mock_run_turn.return_value = mock_resp

        from app.voice.local_voice_service import LocalVoiceService
        v_svc = LocalVoiceService.get_instance()

        with patch.object(v_svc, "synthesize", new_callable=AsyncMock) as mock_synth:
            mock_synth.return_value = [("The current time is 10:00 AM.", fake_wav_bytes)]

            with client.websocket_connect(
                "/ws/conversation",
                headers={"Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}
            ) as ws:
                ws.send_json({"type": "auth", "token": token})
                auth_res = ws.receive_json()
                assert auth_res["type"] == "auth_success"

                ws.send_json({
                    "type": "voice_text",
                    "text": "What time is it?",
                    "session_id": "test_voice_sess",
                })

                chunk_frame = _drain_until(ws, ("voice_audio_chunk",))
                assert chunk_frame["type"] == "voice_audio_chunk"
                assert "audio" in chunk_frame
                assert chunk_frame.get("text") == "The current time is 10:00 AM."


def test_websocket_chat_timeout_returns_error_frame(monkeypatch):
    """Item 8: Backend turn timeout returns error frame with short code CHAT_TIMEOUT, never hangs."""
    client = TestClient(app)

    token_resp = client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
    )
    token = token_resp.json()["token"]

    monkeypatch.setenv("JARVIS_TURN_TIMEOUT_SECONDS", "0.2")

    async def hanging_turn(*args, **kwargs):
        import asyncio
        await asyncio.sleep(5.0)

    with patch("app.ws.conversation.run_turn", side_effect=hanging_turn):
        with client.websocket_connect(
            "/ws/conversation",
            headers={"Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}
        ) as ws:
            ws.send_json({"type": "auth", "token": token})
            assert ws.receive_json()["type"] == "auth_success"

            ws.send_json({
                "type": "chat_text",
                "message": "hang please",
                "session_id": "test_timeout_sess",
            })

            err_frame = _drain_until(ws, ("chat_error",))
            assert err_frame["type"] == "chat_error"
            assert err_frame.get("code") == "CHAT_TIMEOUT"
            assert "90 seconds" in err_frame.get("message") or "timed out" in err_frame.get("message")

            end_frame = _drain_until(ws, ("chat_stream_end",))
            assert end_frame["type"] == "chat_stream_end"


def test_websocket_chat_server_error_returns_error_frame(monkeypatch):
    """Item 8: Backend failure returns error frame with short code SERVER_ERROR, never hangs."""
    client = TestClient(app)

    token_resp = client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
    )
    token = token_resp.json()["token"]

    async def failing_turn(*args, **kwargs):
        raise RuntimeError("Database corruption simulated")

    with patch("app.ws.conversation.run_turn", side_effect=failing_turn):
        with client.websocket_connect(
            "/ws/conversation",
            headers={"Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}
        ) as ws:
            ws.send_json({"type": "auth", "token": token})
            assert ws.receive_json()["type"] == "auth_success"

            ws.send_json({
                "type": "chat_text",
                "message": "fail please",
                "session_id": "test_fail_sess",
            })

            err_frame = _drain_until(ws, ("chat_error",))
            assert err_frame["type"] == "chat_error"
            assert err_frame.get("code") == "SERVER_ERROR"
            assert "Database corruption" in err_frame.get("message")

            end_frame = _drain_until(ws, ("chat_stream_end",))
            assert end_frame["type"] == "chat_stream_end"


def test_frontend_static_files_and_references():
    """(d) Frontend static files referenced in index.html all exist and JS has no syntax or ReferenceErrors."""
    index_path = Path("frontend/index.html")
    assert index_path.exists(), "frontend/index.html missing"
    html = index_path.read_text(encoding="utf-8")

    # Match script src and link href
    script_srcs = re.findall(r'<script\s+[^>]*src=["\']([^"\']+)["\']', html)
    link_hrefs = re.findall(r'<link\s+[^>]*href=["\']([^"\']+)["\']', html)

    for src in script_srcs:
        if src.startswith("http://") or src.startswith("https://"):
            continue
        clean_src = src.split("?")[0]
        file_path = Path("frontend") / clean_src
        assert file_path.exists(), f"Script referenced in index.html does not exist on disk: {clean_src}"

    for href in link_hrefs:
        if href.startswith("http://") or href.startswith("https://"):
            continue
        clean_href = href.split("?")[0]
        file_path = Path("frontend") / clean_href
        assert file_path.exists(), f"Stylesheet referenced in index.html does not exist on disk: {clean_href}"

    # Verify node check on JS files if node is available
    res = subprocess.run(["node", "--check", "frontend/app.js", "frontend/hud.js", "frontend/orb.js"], capture_output=True, text=True)
    assert res.returncode == 0, f"Node syntax check failed: {res.stderr}"

    # Verify no ReferenceError on addChatBubble or renderConfirmationRequest
    node_eval_script = """
    const vm = require('vm');
    const fs = require('fs');
    const code = fs.readFileSync('frontend/app.js', 'utf8');

    function createElement(tag) {
        return {
            className: '',
            dataset: {},
            style: {},
            appendChild(child) {},
            classList: { add() {}, remove() {} },
            addEventListener() {},
            setAttribute() {},
            querySelector() { return null; },
            querySelectorAll() { return []; }
        };
    }

    const sandbox = {
        window: {},
        document: {
            location: { protocol: 'http:', host: '127.0.0.1:8000', hostname: '127.0.0.1', port: '8000' },
            body: { classList: { add() {} } },
            addEventListener() {},
            getElementById(id) { return createElement(id); },
            querySelectorAll() { return []; },
            createElement: createElement
        },
        localStorage: { getItem() { return null; }, setItem() {} },
        location: { protocol: 'http:', host: '127.0.0.1:8000', hostname: '127.0.0.1', port: '8000' },
        navigator: {},
        console: console,
        setTimeout: setTimeout,
        clearTimeout: clearTimeout,
        setInterval: setInterval,
        clearInterval: clearInterval,
        requestAnimationFrame() {},
        WebSocket: function() {},
        Headers: function() {},
        AbortController: AbortController,
        performance: performance
    };
    sandbox.window = sandbox;

    vm.runInNewContext(code, sandbox);

    // Call addChatBubble without passing metadata - MUST NOT throw ReferenceError
    sandbox.addChatBubble('user', 'test message', new Date().toISOString(), null, null);
    sandbox.addChatBubble('assistant', 'test reply', new Date().toISOString(), null, null);

    // Call renderConfirmationRequest - MUST NOT throw ReferenceError
    sandbox.renderConfirmationRequest({ id: '123', tool: 'test', reason: 'test' });
    console.log('SUCCESS');
    """
    res_eval = subprocess.run(["node", "-e", node_eval_script], capture_output=True, text=True)
    assert res_eval.returncode == 0, f"Node runtime eval failed (ReferenceError detected): {res_eval.stderr}"
    assert "SUCCESS" in res_eval.stdout


def test_deep_health_endpoint():
    """Verify GET /health and /status return the complete deep health status payload."""
    client = TestClient(app)
    for endpoint in ("/health", "/status"):
        res = client.get(endpoint, headers={"host": "127.0.0.1:8000"})
        assert res.status_code == 200, f"{endpoint} failed with {res.status_code}"
        data = res.json()
        assert data["backend"] == "online"
        assert data["overall_status"] in ("ok", "degraded", "down")
        assert "uptime_seconds" in data
        assert isinstance(data["uptime_seconds"], (int, float))
        assert data["version"] == "1.0-rc1"
        assert "database_status" in data
        assert "connected" in data["database_status"]
        assert "writable" in data["database_status"]
        assert "ollama_status" in data
        assert "reachable" in data["ollama_status"]
        assert "model_name" in data["ollama_status"]
        assert "voice_status" in data
        assert "stage" in data["voice_status"]
        assert "device" in data["voice_status"]
        assert "memory_backend" in data
        assert data["memory_backend"]["type"] == "sqlite"
        assert isinstance(data["memory_backend"]["count"], int)


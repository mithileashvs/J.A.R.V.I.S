import pytest
from fastapi.testclient import TestClient
from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_voice_transcribe_payload_limit(client):
    oversized_audio = b"\x00" * (15 * 1024 * 1024 + 1024)
    resp = client.post(
        "/api/voice/transcribe",
        content=oversized_audio,
        headers={"Content-Type": "audio/wav"},
    )
    assert resp.status_code == 413
    assert "Audio payload too large" in resp.json().get("detail", "")


def test_voice_synthesize_text_limit(client):
    oversized_text = "A" * 2001
    resp = client.post(
        "/api/voice/synthesize",
        json={"text": oversized_text},
    )
    assert resp.status_code == 413
    assert "Text length exceeds maximum limit" in resp.json().get("detail", "")


def test_chat_upload_file_limit(client):
    oversized_file = b"x" * (25 * 1024 * 1024 + 1024)
    resp = client.post(
        "/chat/upload",
        data={"message": "check oversized", "session_id": "test-session"},
        files={"file": ("huge.txt", oversized_file, "text/plain")},
    )
    assert resp.status_code == 413
    assert "File too large" in resp.json().get("detail", "")


def test_chat_upload_content_length_header_limit(client):
    """Early rejection based on Content-Length header before reading payload."""
    resp = client.post(
        "/chat/upload",
        data={"message": "check header", "session_id": "test-session"},
        files={"file": ("file.txt", b"small content", "text/plain")},
        headers={"Content-Length": str(30 * 1024 * 1024)},
    )
    assert resp.status_code == 413
    assert "File too large" in resp.json().get("detail", "")


def test_auth_verify_rate_limiting(client):
    """Abuse protection: rapid requests to /api/auth/verify trigger rate limiting."""
    from app.main import _auth_verify_tracker
    import app.config as cfg
    _auth_verify_tracker.clear()
    token = getattr(cfg, "API_KEY", "test_key")
    headers = {"Authorization": f"Bearer {token}"}

    # Fill rate limit quota
    for _ in range(60):
        r = client.get("/api/auth/verify", headers=headers)
        assert r.status_code == 200

    # 61st request must be rate limited (429)
    r_overflow = client.get("/api/auth/verify", headers=headers)
    assert r_overflow.status_code == 429
    assert "Rate limit exceeded" in r_overflow.json().get("detail", "")


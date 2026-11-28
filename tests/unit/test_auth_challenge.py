import hmac
import hashlib
import pytest
from fastapi.testclient import TestClient
from app.main import app
import app.config as config

client = TestClient(app)

def test_auth_challenge_public_route_without_token(monkeypatch):
    """Verify /api/auth/challenge does not require Authorization Bearer header."""
    monkeypatch.setattr(config, "API_KEY", "test_secret_for_challenge_route_123")
    resp = client.post("/api/auth/challenge", json={"nonce": "a1b2c3d4e5f60718293a4b5c6d7e8f90"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["server_id"] == "jarvis-backend"
    assert "proof" in data

def test_auth_challenge_hmac_proof_verification(monkeypatch):
    """Verify /api/auth/challenge returns valid HMAC-SHA256 proof of nonce."""
    test_key = "secret_verification_key_test_123"
    monkeypatch.setattr(config, "API_KEY", test_key)

    nonce = "deadbeefcafebabe0123456789abcdef"
    expected_proof = hmac.new(test_key.encode("utf-8"), nonce.encode("utf-8"), hashlib.sha256).hexdigest()

    resp = client.post("/api/auth/challenge", json={"nonce": nonce})
    assert resp.status_code == 200
    data = resp.json()
    assert data["server_id"] == "jarvis-backend"
    assert data["proof"] == expected_proof

def test_auth_challenge_missing_nonce():
    """Verify /api/auth/challenge returns 400 or 422 when nonce is missing."""
    resp = client.post("/api/auth/challenge", json={})
    assert resp.status_code in (400, 422)

def test_auth_challenge_invalid_payload():
    """Verify /api/auth/challenge returns 400 or 422 when body is not valid JSON object."""
    resp = client.post("/api/auth/challenge", content="invalid json", headers={"content-type": "application/json"})
    assert resp.status_code in (400, 422)

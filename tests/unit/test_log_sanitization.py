"""
tests/unit/test_log_sanitization.py - Security test verifying no secrets appear in logs.
"""

import logging
import io
import pytest
from fastapi.testclient import TestClient
from app.main import app, _reset_bootstrap_rate_limits
import app.config as config


def test_bootstrap_token_issuance_does_not_log_token(monkeypatch, caplog):
    """Verify bootstrap token endpoint logs issuance WITHOUT including the token value."""
    _reset_bootstrap_rate_limits()
    fake_secret = "SUPER_SECRET_TOKEN_DO_NOT_LEAK_987654321"
    monkeypatch.setattr(config, "API_KEY", fake_secret)

    client = TestClient(app, client=("127.0.0.1", 50000))

    with caplog.at_level(logging.INFO):
        res = client.get(
            "/api/auth/token",
            headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
        )
        assert res.status_code == 200
        assert res.json()["token"] == fake_secret

    # Check all captured log output
    full_log_text = " ".join(record.getMessage() for record in caplog.records)
    assert fake_secret not in full_log_text, "CRITICAL: Secret token leaked into application logs!"
    assert "[auth] Bootstrap token issued" in full_log_text


def test_bearer_auth_does_not_log_token(monkeypatch, caplog):
    """Verify authenticated request logs do not echo raw Bearer tokens."""
    _reset_bootstrap_rate_limits()
    fake_token = "BEARER_AUTH_SECRET_KEY_1234567890"
    monkeypatch.setattr(config, "API_KEY", fake_token)
    monkeypatch.setattr(config, "ENABLE_LAN", True)

    client = TestClient(app, client=("127.0.0.1", 50000))

    with caplog.at_level(logging.DEBUG):
        res = client.get(
            "/api/auth/verify",
            headers={
                "host": "127.0.0.1:8000",
                "authorization": f"Bearer {fake_token}"
            }
        )
        assert res.status_code == 200

    full_log_text = " ".join(record.getMessage() for record in caplog.records)
    assert fake_token not in full_log_text, "CRITICAL: Bearer token leaked into logs!"


def test_query_param_token_rejected_without_logging_secret(monkeypatch, caplog):
    """Verify token in query parameters is rejected without leaking the value in server logs."""
    secret_param = "TOKEN_IN_URL_LEAK_CHECK_9999"
    client = TestClient(app, client=("127.0.0.1", 50000))

    with caplog.at_level(logging.DEBUG):
        res = client.get(f"/health?token={secret_param}", headers={"host": "127.0.0.1:8000"})
        assert res.status_code == 400

    # Inspect server-side log records (exclude the test client httpx outgoing request log)
    server_records = [r for r in caplog.records if not r.name.startswith("httpx")]
    full_log_text = " ".join(record.getMessage() for record in server_records)
    assert secret_param not in full_log_text, "CRITICAL: Query parameter token leaked in server logs!"

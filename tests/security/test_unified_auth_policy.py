"""
tests/security/test_unified_auth_policy.py

Comprehensive regression tests for Security Task A — Unified Authentication Policy (JAR-010):
1. Verified loopback clients (127.0.0.1, ::1, localhost).
2. Missing or unknown client addresses (empty string or None) must fail closed.
3. Unauthorized LAN and remote requests must fail closed regardless of ENABLE_LAN setting.
4. Valid authenticated requests with Bearer tokens succeed.
5. Invalid tokens fail.
6. Malformed authorization headers fail.
7. Spoofed forwarded headers cannot bypass authentication.
8. WebSocket authentication policy consistency with HTTP.
"""

import pytest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from app.main import app
import app.config as config
from app.core.network_security import (
    _is_loopback_connection,
    _is_request_authenticated,
    verify_token_constant_time,
    set_loopback_validator,
)


@pytest.fixture(autouse=True)
def clean_loopback_validator():
    set_loopback_validator(None)
    yield
    set_loopback_validator(None)


def test_missing_client_host_fails_closed():
    """Missing or empty client host must never be treated as loopback."""
    assert _is_loopback_connection("", "") is False
    assert _is_loopback_connection(None, "") is False
    assert _is_loopback_connection("   ", "") is False


def test_verified_loopback_hosts():
    """Genuine loopback hosts must be detected."""
    assert _is_loopback_connection("127.0.0.1", "") is True
    assert _is_loopback_connection("::1", "") is True
    assert _is_loopback_connection("localhost", "") is True
    # JAR-047: Test-specific hosts must NEVER be trusted as loopback in production
    assert _is_loopback_connection("testserver", "") is False
    assert _is_loopback_connection("testclient", "") is False


def test_remote_client_not_loopback():
    """LAN and public IP addresses are not loopback."""
    assert _is_loopback_connection("192.168.1.15", "") is False
    assert _is_loopback_connection("10.0.0.2", "") is False
    assert _is_loopback_connection("172.16.0.10", "") is False
    assert _is_loopback_connection("203.0.113.195", "") is False


def test_spoofed_forwarded_for_from_remote():
    """An external client providing X-Forwarded-For: 127.0.0.1 must not be trusted as loopback."""
    assert _is_loopback_connection("192.168.1.100", "127.0.0.1") is False
    assert _is_loopback_connection("203.0.113.1", "::1, 127.0.0.1") is False


def test_http_auth_non_loopback_rejected_when_lan_disabled(monkeypatch):
    """When LAN mode is disabled, non-loopback requests without valid token MUST be rejected."""
    monkeypatch.setattr(config, "ENABLE_LAN", False)
    monkeypatch.setattr(config, "API_KEY", "super-secret-key-32-chars-long!")

    req = MagicMock()
    req.client.host = "192.168.1.50"
    req.url.path = "/api/workstation/metrics"
    req.headers = {}
    assert _is_request_authenticated(req) is False


def test_http_auth_non_loopback_rejected_when_lan_enabled(monkeypatch):
    """When LAN mode is enabled, non-loopback requests without valid token MUST be rejected."""
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setattr(config, "API_KEY", "super-secret-key-32-chars-long!")

    req = MagicMock()
    req.client.host = "192.168.1.50"
    req.url.path = "/api/workstation/metrics"
    req.headers = {}
    assert _is_request_authenticated(req) is False


def test_http_auth_non_loopback_allowed_with_valid_bearer(monkeypatch):
    """Non-loopback requests with valid Bearer token succeed."""
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setattr(config, "API_KEY", "super-secret-key-32-chars-long!")

    req = MagicMock()
    req.client.host = "192.168.1.50"
    req.url.path = "/api/workstation/metrics"
    req.headers = {"Authorization": "Bearer super-secret-key-32-chars-long!"}
    assert _is_request_authenticated(req) is True


def test_http_auth_malformed_header_rejected(monkeypatch):
    """Malformed Authorization headers must be rejected."""
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setattr(config, "API_KEY", "super-secret-key-32-chars-long!")

    for malformed in [
        "Basic dXNlcjpwYXNz",
        "Token super-secret-key-32-chars-long!",
        "Bearer",
        "Bearer ",
        "bearer super-secret-key-32-chars-long!",  # standard is title-case Bearer
        "BearerWrongFormat",
    ]:
        req = MagicMock()
        req.client.host = "192.168.1.50"
        req.url.path = "/api/workstation/metrics"
        req.headers = {"Authorization": malformed}
        assert _is_request_authenticated(req) is False, f"Expected reject for: {malformed}"


def test_constant_time_verification():
    """verify_token_constant_time returns True for exact match, False otherwise."""
    assert verify_token_constant_time("test-token", "test-token") is True
    assert verify_token_constant_time("test-token", "wrong-token") is False
    assert verify_token_constant_time("", "key") is False
    assert verify_token_constant_time("tok", "") is False
    assert verify_token_constant_time(None, "key") is False


def test_websocket_non_loopback_auth_required(monkeypatch):
    """WebSocket from non-loopback requires authentication even when ENABLE_LAN is False."""
    monkeypatch.setattr(config, "ENABLE_LAN", False)
    monkeypatch.setattr(config, "API_KEY", "super-secret-key-32-chars-long!")

    client = TestClient(app, client=("192.168.1.50", 55000))
    # Handshake with invalid token should fail with 4401
    with pytest.raises(Exception):
        with client.websocket_connect(
            "/ws/conversation",
            headers={"authorization": "Bearer wrong-token"}
        ) as ws:
            pass

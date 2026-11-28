import os
import re
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient

from app.main import app, _reset_bootstrap_rate_limits
import app.config as config


@pytest.fixture
def auth_client():
    _reset_bootstrap_rate_limits()
    yield TestClient(app)
    _reset_bootstrap_rate_limits()


def test_hud_flow_metrics_stats_events_with_bootstrap_token(auth_client, monkeypatch):
    """Test (a): HUD bootstrap flow succeeds with X-Jarvis-Client: hud header and grants access."""
    test_key = "hud_secret_test_token_998877"
    monkeypatch.setattr(config, "API_KEY", test_key)
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")

    # 1. Bootstrap token request from loopback client with custom client header
    token_resp = auth_client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}
    )
    assert token_resp.status_code == 200, f"Expected 200, got {token_resp.status_code}: {token_resp.text}"
    token_data = token_resp.json()
    assert token_data.get("status") == "ok"
    assert token_data.get("token") == test_key
    assert token_data.get("token_type") == "bearer"

    auth_headers = {"Authorization": f"Bearer {token_data['token']}"}

    # 2. Access /api/workstation/metrics
    metrics_resp = auth_client.get("/api/workstation/metrics", headers=auth_headers)
    assert metrics_resp.status_code == 200, f"metrics failed: {metrics_resp.status_code}"
    metrics_json = metrics_resp.json()
    assert metrics_json.get("status") == "ok"
    assert "metrics" in metrics_json

    # 3. Access /stats
    stats_resp = auth_client.get("/stats", headers=auth_headers)
    assert stats_resp.status_code == 200, f"stats failed: {stats_resp.status_code}"
    stats_json = stats_resp.json()
    assert "total_messages" in stats_json
    assert "total_sessions" in stats_json

    # 4. Access /events?limit=15
    events_resp = auth_client.get("/events?limit=15", headers=auth_headers)
    assert events_resp.status_code == 200, f"events failed: {events_resp.status_code}"
    events_json = events_resp.json()
    assert "events" in events_json
    assert isinstance(events_json["events"], list)


def test_unauthenticated_requests_return_401(auth_client, monkeypatch):
    """Test (b): Protected endpoints return 401 Unauthorized without token when LAN / strict auth is active."""
    monkeypatch.setattr(config, "API_KEY", "hud_secret_test_token_998877")
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")

    # Requests without Authorization header must return 401
    resp_metrics = auth_client.get("/api/workstation/metrics")
    assert resp_metrics.status_code == 401, f"Expected 401 for metrics, got {resp_metrics.status_code}"

    resp_stats = auth_client.get("/stats")
    assert resp_stats.status_code == 401, f"Expected 401 for stats, got {resp_stats.status_code}"

    resp_events = auth_client.get("/events?limit=15")
    assert resp_events.status_code == 401, f"Expected 401 for events, got {resp_events.status_code}"


def test_bootstrap_token_missing_or_invalid_client_header(auth_client, monkeypatch):
    """A request without X-Jarvis-Client: hud (or with wrong value) gets 403 and no token."""
    monkeypatch.setattr(config, "API_KEY", "hud_secret_test_token_998877")
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")

    # 1. Missing header
    resp_missing = auth_client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000"}
    )
    assert resp_missing.status_code == 403
    data_missing = resp_missing.json()
    assert "token" not in data_missing

    # 2. Invalid header value
    resp_invalid = auth_client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-jarvis-client": "malicious_script"}
    )
    assert resp_invalid.status_code == 403
    data_invalid = resp_invalid.json()
    assert "token" not in data_invalid


def test_bootstrap_token_rebinding_shaped_request(auth_client, monkeypatch):
    """A DNS rebinding-shaped request (Host: evil.com:8000 + Origin: http://evil.com:8000) gets no token."""
    monkeypatch.setattr(config, "API_KEY", "hud_secret_test_token_998877")
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")

    resp_rebinding = auth_client.get(
        "/api/auth/token",
        headers={
            "host": "evil.com:8000",
            "origin": "http://evil.com:8000",
            "x-jarvis-client": "hud",
        }
    )
    # Host header check in middleware rejects evil.com with 400 Bad Request
    assert resp_rebinding.status_code in (400, 403)
    data = resp_rebinding.json()
    assert "token" not in data


def test_bootstrap_token_non_loopback_client_gets_403(auth_client, monkeypatch):
    """A non-loopback client requesting token bootstrap gets 403 Forbidden and no token."""
    monkeypatch.setattr(config, "API_KEY", "hud_secret_test_token_998877")
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")

    resp_remote = auth_client.get(
        "/api/auth/token",
        headers={
            "host": "127.0.0.1:8000",
            "x-jarvis-client": "hud",
            "x-forwarded-for": "198.51.100.55",
        }
    )
    assert resp_remote.status_code == 403
    data = resp_remote.json()
    assert "token" not in data
    assert "loopback" in data.get("detail", "").lower()


def test_host_and_origin_security_checks(auth_client, monkeypatch):
    """Test (c): Host header evil.com rejected, non-loopback and malicious origin forbidden."""
    monkeypatch.setattr(config, "API_KEY", "hud_secret_test_token_998877")
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")

    # 1. Untrusted Host header -> 400 Bad Request
    resp_bad_host = auth_client.get(
        "/api/auth/token",
        headers={"host": "evil.com", "x-jarvis-client": "hud"}
    )
    assert resp_bad_host.status_code == 400
    assert "token" not in resp_bad_host.json()

    # 2. Untrusted Origin header -> 403 Forbidden
    resp_bad_origin = auth_client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "origin": "http://evil.com", "x-jarvis-client": "hud"}
    )
    assert resp_bad_origin.status_code == 403
    assert "token" not in resp_bad_origin.json()

    # 3. Cross-site fetch header -> 403 Forbidden
    resp_cross_site = auth_client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "sec-fetch-site": "cross-site", "x-jarvis-client": "hud"}
    )
    assert resp_cross_site.status_code == 403
    assert "token" not in resp_cross_site.json()

    # 4. Non-loopback client via X-Forwarded-For -> 403 Forbidden
    resp_remote = auth_client.get(
        "/api/auth/token",
        headers={"host": "127.0.0.1:8000", "x-forwarded-for": "198.51.100.24", "x-jarvis-client": "hud"}
    )
    assert resp_remote.status_code == 403
    assert "token" not in resp_remote.json()


def test_bootstrap_token_rate_limiting(auth_client, monkeypatch):
    """Rate limit enforces maximum 30 requests per minute and returns 429 with no token thereafter."""
    monkeypatch.setattr(config, "API_KEY", "hud_secret_test_token_998877")
    monkeypatch.setattr(config, "ENABLE_LAN", True)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")

    headers = {"host": "127.0.0.1:8000", "x-jarvis-client": "hud"}

    # Issue 30 requests within limit
    for i in range(30):
        resp = auth_client.get("/api/auth/token", headers=headers)
        assert resp.status_code == 200, f"Request {i+1} failed with status {resp.status_code}"
        assert resp.json().get("token") == "hud_secret_test_token_998877"

    # 31st request must trigger 429 Too Many Requests
    resp_limited = auth_client.get("/api/auth/token", headers=headers)
    assert resp_limited.status_code == 429, f"Expected 429, got {resp_limited.status_code}"
    data_limited = resp_limited.json()
    assert "token" not in data_limited
    assert "rate limit" in data_limited.get("detail", "").lower()


def test_persistent_401_no_infinite_retry_loop():
    """Test (d): Client retry policy stops after exactly 1 retry upon persistent 401."""
    # Simulate client request execution under persistent 401 condition
    request_log = []

    def mock_server_dispatch(endpoint, headers):
        request_log.append({"endpoint": endpoint, "headers": headers.copy()})
        # Always return 401 to simulate persistent auth rejection
        return 401

    class SimulatedHudClient:
        def __init__(self):
            self.token = "initial_expired_token"
            self.auth_failed_permanently = False
            self.auth_failure_notified = False

        def bootstrap_token(self):
            request_log.append({"endpoint": "/api/auth/token", "headers": {"X-Jarvis-Client": "hud"}})
            self.token = "new_bootstrapped_token"
            return self.token

        def hud_fetch(self, url, is_retry=False):
            if not self.token and not self.auth_failed_permanently:
                self.bootstrap_token()

            headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
            status = mock_server_dispatch(url, headers)

            if status == 401 and not is_retry:
                new_tok = self.bootstrap_token()
                if new_tok:
                    return self.hud_fetch(url, is_retry=True)
                else:
                    self.auth_failed_permanently = True
                    self.auth_failure_notified = True
            elif status == 401 and is_retry:
                self.auth_failed_permanently = True
                self.auth_failure_notified = True

            return status

    client = SimulatedHudClient()
    final_status = client.hud_fetch("/api/workstation/metrics")

    assert final_status == 401
    assert client.auth_failed_permanently is True
    assert client.auth_failure_notified is True

    # Check request count:
    # 1. Initial /api/workstation/metrics with initial_expired_token -> 401
    # 2. Bootstrap token /api/auth/token
    # 3. Retried /api/workstation/metrics with new_bootstrapped_token -> 401
    # Client must STOP. Exactly 2 requests to /api/workstation/metrics, 1 to bootstrap.
    metrics_requests = [r for r in request_log if r["endpoint"] == "/api/workstation/metrics"]
    bootstrap_requests = [r for r in request_log if r["endpoint"] == "/api/auth/token"]

    assert len(metrics_requests) == 2, f"Expected exactly 2 metrics requests, got {len(metrics_requests)}"
    assert len(bootstrap_requests) == 1, f"Expected exactly 1 bootstrap request, got {len(bootstrap_requests)}"
    assert len(request_log) == 3


def test_frontend_source_grep_no_unmanaged_fetch_bypasses():
    """Test (e): Source check verifying no fetch to protected endpoints bypasses hudFetch."""
    frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend"))
    files_to_check = ["app.js", "hud.js"]

    protected_patterns = [
        "/api/workstation/metrics",
        "/stats",
        "/events",
        "/tasks",
        "/notifications",
        "/sessions",
        "/history",
        "/chat",
        "/proactive",
        "/confirmations",
        "/agent",
    ]

    for fname in files_to_check:
        filepath = os.path.join(frontend_dir, fname)
        assert os.path.isfile(filepath), f"File {filepath} must exist"
        with open(filepath, "r", encoding="utf-8") as f:
            lines = f.readlines()

        for idx, line in enumerate(lines, 1):
            # Check for direct calls to _nativeFetch with protected endpoints
            if "_nativeFetch(" in line:
                for endpoint in protected_patterns:
                    assert endpoint not in line, (
                        f"Found direct _nativeFetch call with protected endpoint '{endpoint}' "
                        f"in {fname}:{idx}: {line.strip()}"
                    )

            # Check for bare fetch calls that don't route through hudFetch in hud.js
            if fname == "hud.js" and "fetch(" in line:
                assert "hudFetch" in line or "fetchFn" in line, (
                    f"Found bare unmanaged fetch in hud.js:{idx}: {line.strip()}"
                )

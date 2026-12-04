import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.main import app
from app.core.network_security import _is_loopback_connection, _is_request_authenticated


@pytest.fixture
def client():
    return TestClient(app)


def test_suffix_auth_bypass_prevented_on_non_get(client):
    """POST/PUT/DELETE requests with static file extensions must NOT bypass authentication."""
    with patch("app.config.ENABLE_LAN", True), \
         patch("app.config.API_KEY", "supersecret123"), \
         patch("app.core.network_security._is_loopback_connection", return_value=False):
        # A remote POST request targeting an endpoint ending with .js or .png must be 401
        res = client.post("/api/chat.js", json={"message": "hello"})
        assert res.status_code == 401
        assert "Unauthorized" in res.json().get("detail", "")


def test_suffix_auth_bypass_prevented_on_api_endpoints(client):
    """GET requests to API endpoints must not bypass auth simply because of a file extension."""
    with patch("app.config.ENABLE_LAN", True), \
         patch("app.config.API_KEY", "supersecret123"), \
         patch("app.core.network_security._is_loopback_connection", return_value=False):
        res = client.get("/api/notes.json")
        assert res.status_code == 401


def test_static_files_accessible_for_get(client):
    """Legitimate static files in frontend/ remain accessible via GET without authentication."""
    res = client.get("/index.html")
    # index.html exists in frontend/
    assert res.status_code == 200


def test_loopback_connection_detection():
    # Direct loopback with no proxy headers
    assert _is_loopback_connection("127.0.0.1", "") is True
    assert _is_loopback_connection("::1", "") is True
    assert _is_loopback_connection("localhost", "") is True

    # Remote client attempting to spoof loopback via headers
    assert _is_loopback_connection("192.168.1.100", "127.0.0.1") is False

    # Local reverse proxy forwarding a remote client
    assert _is_loopback_connection("127.0.0.1", "192.168.1.50") is False
    assert _is_loopback_connection("127.0.0.1", "127.0.0.1, 10.0.0.5") is False

    # Local proxy forwarding another local service
    assert _is_loopback_connection("127.0.0.1", "127.0.0.1, ::1") is True


def test_request_authenticated_checks_proxy_headers():
    mock_request = MagicMock()
    mock_request.client.host = "127.0.0.1"
    mock_request.url.path = "/api/chat"
    mock_request.headers = {"x-real-ip": "192.168.1.100"}

    with patch("app.config.ENABLE_LAN", True), \
         patch("app.config.API_KEY", "secretkey"):
        # Remote IP in X-Real-IP requires authentication
        assert _is_request_authenticated(mock_request) is False

        # Supplying valid bearer token succeeds
        mock_request.headers["Authorization"] = "Bearer secretkey"
        assert _is_request_authenticated(mock_request) is True


def test_gemini_provider_uses_header_auth():
    from app.ai.gemini_provider import GeminiProvider

    with patch("app.config.GEMINI_ENABLED", True), \
         patch("app.config.CLOUD_USE_ENABLED", True):
        provider = GeminiProvider(api_key="test-gemini-key")
        assert "?key=" not in provider._endpoint_url()
        assert provider._endpoint_url().endswith(":generateContent")

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "Hello world"}]}}]
        }

        with patch("httpx.Client.post", return_value=mock_resp) as mock_post:
            res = provider.generate_content("Hello")
            assert res == "Hello world"
            mock_post.assert_called_once()
            headers = mock_post.call_args[1].get("headers", {})
            assert headers.get("x-goog-api-key") == "test-gemini-key"


def test_launcher_no_shell_true():
    from app.launcher import free_port_if_stale

    # 1. Foreign/unverified PID must NEVER be terminated
    with patch("sys.platform", "win32"), \
         patch("subprocess.check_output", return_value="  TCP    127.0.0.1:8000         0.0.0.0:0              LISTENING       99999\n") as mock_out, \
         patch("app.core.process_guard.verify_jarvis_process", return_value=(False, "foreign process")), \
         patch("subprocess.run") as mock_run, \
         patch("os.getpid", return_value=1234):
        assert free_port_if_stale(8000) is False
        assert mock_out.called
        assert mock_out.call_args[0][0] == ["netstat", "-ano"]
        assert "shell" not in mock_out.call_args[1] or mock_out.call_args[1]["shell"] is False
        assert not mock_run.called

    # 2. Verified J.A.R.V.I.S. PID terminates via list args with shell=False (never shell=True)
    with patch("sys.platform", "win32"), \
         patch("subprocess.check_output", return_value="  TCP    127.0.0.1:8000         0.0.0.0:0              LISTENING       99999\n") as mock_out, \
         patch("app.core.process_guard.verify_jarvis_process", return_value=(True, "verified jarvis")), \
         patch("app.core.process_guard.safe_terminate_process", return_value=True) as mock_term, \
         patch("os.getpid", return_value=1234), \
         patch("time.sleep"):
        assert free_port_if_stale(8000) is True
        assert mock_out.call_args[0][0] == ["netstat", "-ano"]
        assert "shell" not in mock_out.call_args[1] or mock_out.call_args[1]["shell"] is False
        mock_term.assert_called_once_with(99999)


def test_config_key_aliases(monkeypatch):
    import importlib
    import app.config

    monkeypatch.setenv("GOOGLE_API_KEY", "aliased_key_123")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    importlib.reload(app.config)

    assert app.config.GEMINI_API_KEY == "aliased_key_123"

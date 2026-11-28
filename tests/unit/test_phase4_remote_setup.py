"""
tests/unit/test_phase4_remote_setup.py - Unit tests for remote setup tooling (Phase 4 Task 4).
"""

import io
import json
import urllib.error
from unittest.mock import MagicMock, patch
import pytest

from scripts.generate_token import generate_token
from scripts.check_remote_setup import probe_endpoint


def test_generate_token_format():
    token = generate_token(32)
    assert isinstance(token, str)
    assert len(token) == 64  # 32 bytes = 64 hex chars
    # Ensure hex characters only
    int(token, 16)

    # Entropy check: successive tokens must differ
    token2 = generate_token(32)
    assert token != token2


def test_probe_endpoint_invalid_url():
    success, report = probe_endpoint("not-a-valid-url")
    assert not success
    assert "Invalid URL scheme" in report["error"]

    success, report = probe_endpoint("ftp://example.com")
    assert not success
    assert "Invalid URL scheme" in report["error"]


def test_probe_endpoint_success_http():
    mock_resp = MagicMock()
    mock_resp.getcode.return_value = 200
    mock_resp.read.return_value = b'{"status": "ok", "authenticated": true, "version": "4.0.0"}'

    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        success, report = probe_endpoint("http://192.168.1.50:8000", token="secret-token")

        assert success is True
        assert report["status_code"] == 200
        assert report["is_tls"] is False
        assert report["authenticated"] is True
        assert report["server_info"]["version"] == "4.0.0"
        assert report["latency_ms"] is not None
        assert report["error"] is None

        # Verify request headers
        args, kwargs = mock_urlopen.call_args
        req = args[0]
        assert req.get_header("Authorization") == "Bearer secret-token"
        assert req.full_url == "http://192.168.1.50:8000/status"


def test_probe_endpoint_tls():
    mock_resp = MagicMock()
    mock_resp.getcode.return_value = 200
    mock_resp.version = "TLSv1.3"
    mock_resp.read.return_value = b'{"status": "ok"}'

    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.return_value.__enter__.return_value = mock_resp

        success, report = probe_endpoint("https://jarvis.example.ts.net", token="ts-token")

        assert success is True
        assert report["is_tls"] is True
        assert report["tls_version"] == "TLSv1.3"


def test_probe_endpoint_http_401_unauthorized():
    err = urllib.error.HTTPError(
        url="http://192.168.1.50:8000/status",
        code=401,
        msg="Unauthorized",
        hdrs={},
        fp=io.BytesIO(b"Unauthorized"),
    )

    with patch("urllib.request.urlopen", side_effect=err):
        success, report = probe_endpoint("http://192.168.1.50:8000", token="bad-token")

        assert success is False
        assert report["status_code"] == 401
        assert "Bearer token rejected" in report["error"]


def test_probe_endpoint_connection_refused():
    err = urllib.error.URLError(reason="Connection refused")

    with patch("urllib.request.urlopen", side_effect=err):
        success, report = probe_endpoint("http://192.168.1.50:8000")

        assert success is False
        assert "Connection failed: Connection refused" in report["error"]

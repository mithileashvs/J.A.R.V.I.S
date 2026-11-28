"""
tests/security/test_proxy_header_security.py - Comprehensive proxy header validation & anti-spoofing tests.

Validates all 9 required proxy scenarios:
1. Direct IPv4 loopback.
2. Direct IPv6 loopback.
3. Direct localhost.
4. Remote IPv4 client.
5. Loopback client with remote X-Forwarded-For.
6. Loopback client with remote X-Real-IP.
7. Multiple forwarded hops containing a remote address.
8. Spoofed forwarded headers from an external client.
9. Empty and malformed forwarded values.
"""

import pytest
from unittest.mock import MagicMock, patch
from app.core.network_security import (
    _is_loopback_connection,
    _is_request_authenticated,
    set_loopback_validator,
)
import app.config as config


class TestProxyHeaderValidation:
    """Test proxy-header security in pure production mode (no mock validator injected)."""

    def setup_method(self):
        set_loopback_validator(None)

    def teardown_method(self):
        set_loopback_validator(None)

    def test_1_direct_ipv4_loopback(self):
        assert _is_loopback_connection("127.0.0.1", "") is True

    def test_2_direct_ipv6_loopback(self):
        assert _is_loopback_connection("::1", "") is True

    def test_3_direct_localhost(self):
        assert _is_loopback_connection("localhost", "") is True

    def test_4_remote_ipv4_client(self):
        assert _is_loopback_connection("192.168.1.100", "") is False
        assert _is_loopback_connection("10.0.0.5", "") is False

    def test_5_loopback_with_remote_x_forwarded_for(self):
        # A local reverse proxy forwarding a remote client must not be treated as loopback
        assert _is_loopback_connection("127.0.0.1", "192.168.1.50") is False

    def test_6_loopback_with_remote_x_real_ip(self):
        # Remote IP in X-Real-IP requires authentication
        req = MagicMock()
        req.client.host = "127.0.0.1"
        req.url.path = "/api/chat"
        req.headers = {"x-real-ip": "192.168.1.100"}
        with patch.object(config, "ENABLE_LAN", True), patch.object(config, "API_KEY", "secret123"):
            assert _is_request_authenticated(req) is False
            req.headers["Authorization"] = "Bearer secret123"
            assert _is_request_authenticated(req) is True

    def test_7_multiple_forwarded_hops_containing_remote(self):
        # Multi-hop where one hop is remote
        assert _is_loopback_connection("127.0.0.1", "127.0.0.1, 10.0.0.5") is False
        assert _is_loopback_connection("127.0.0.1", "192.168.1.1, 127.0.0.1") is False
        # All hops loopback -> True
        assert _is_loopback_connection("127.0.0.1", "127.0.0.1, ::1, localhost") is True

    def test_8_spoofed_forwarded_headers_from_external_client(self):
        # External client cannot spoof loopback by injecting X-Forwarded-For: 127.0.0.1
        assert _is_loopback_connection("192.168.1.200", "127.0.0.1") is False
        assert _is_loopback_connection("10.0.0.1", "localhost") is False

    def test_9_empty_and_malformed_forwarded_values(self):
        # Empty / whitespace-only hops should be safely ignored
        assert _is_loopback_connection("127.0.0.1", " , ,  ") is True
        # Malformed hop string must fail closed
        assert _is_loopback_connection("127.0.0.1", "malformed_domain_or_ip") is False
        assert _is_loopback_connection("127.0.0.1", "999.999.999.999") is False

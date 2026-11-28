"""
tests/security/test_ssrf_protection.py - Behavioural SSRF and DNS Protection Tests (Audit Finding S4).
"""

import pytest
import socket
from unittest.mock import patch, MagicMock
from app.core.network_security import is_safe_url, validate_safe_url
from app.tools.research_engine import fetch_page_content
import urllib.error


class TestSSRFAddressFiltering:
    def test_ipv4_mapped_ipv6_loopback_blocked(self):
        safe, reason = is_safe_url("http://[::ffff:127.0.0.1]/", resolve_dns=False)
        assert safe is False
        assert "Loopback" in reason or "blocked" in reason

        safe2, reason2 = is_safe_url("http://[::ffff:7f00:1]/", resolve_dns=False)
        assert safe2 is False

    def test_cgnat_subnet_blocked(self):
        safe, reason = is_safe_url("http://100.64.0.1/", resolve_dns=False)
        assert safe is False
        assert "100.64.0.0/10" in reason or "blocked" in reason

    def test_decimal_octal_hex_ip_forms_blocked(self):
        # 2130706433 is 127.0.0.1 in decimal integer format
        safe_dec, _ = is_safe_url("http://2130706433/", resolve_dns=False)
        assert safe_dec is False

        # 0x7f000001 is 127.0.0.1 in hex format
        safe_hex, _ = is_safe_url("http://0x7f000001/", resolve_dns=False)
        assert safe_hex is False

        # 0177.0.0.1 is 127.0.0.1 in octal dotted format
        safe_oct, _ = is_safe_url("http://0177.0.0.1/", resolve_dns=False)
        assert safe_oct is False

    def test_dns_resolution_failure_fails_closed(self):
        """When DNS resolution throws gaierror or fails, must return False (fail closed)."""
        with patch("socket.getaddrinfo", side_effect=socket.gaierror("Name or service not known")):
            safe, reason = is_safe_url("http://nonexistent-domain-for-testing-ssrf-jarvis.com/")
            assert safe is False
            assert "DNS resolution failed" in reason


class TestSSRFRedirectHandling:
    @pytest.mark.asyncio
    async def test_redirect_to_loopback_blocked_at_hop(self):
        """Simulate an HTTP 302 redirect from a benign URL to 127.0.0.1 - must be blocked."""
        class MockHTTPError(urllib.error.HTTPError):
            def __init__(self, url, code, msg, hdrs, fp):
                self.code = code
                self.headers = hdrs
                super().__init__(url, code, msg, hdrs, fp)

        headers = MagicMock()
        headers.get.return_value = "http://127.0.0.1:8000/status"

        with patch("urllib.request.OpenerDirector.open", side_effect=MockHTTPError("http://example.com/start", 302, "Found", headers, None)):
            from app.core.network_security import is_safe_url as real_is_safe_url
            def selective_is_safe(url, **kwargs):
                if "example.com" in url:
                    return True, "Safe initiator"
                return real_is_safe_url(url, **kwargs)

            with patch("app.tools.research_engine.is_safe_url", side_effect=selective_is_safe):
                content, title, status = await fetch_page_content("http://example.com/start")
                assert "blocked" in status

    @pytest.mark.asyncio
    async def test_redirect_exceeding_max_3_hops_fails(self):
        """More than 3 redirects must fail closed."""
        class MockHTTPError(urllib.error.HTTPError):
            def __init__(self, url, code, msg, hdrs, fp):
                self.code = code
                self.headers = hdrs
                super().__init__(url, code, msg, hdrs, fp)

        headers = MagicMock()
        headers.get.return_value = "http://example.com/loop"

        with patch("urllib.request.OpenerDirector.open", side_effect=MockHTTPError("http://example.com/start", 302, "Found", headers, None)):
            with patch("app.tools.research_engine.is_safe_url", return_value=(True, "Safe")):
                content, title, status = await fetch_page_content("http://example.com/start")
                assert "Too many redirects" in status

"""
tests/security/test_s2_s4_s5_regression.py - Permanent behavioural regression tests for S2, S4, and S5.
Ensures that sensitive file protection, SSRF URL/redirect validation, and Android pre-identity challenge cannot regress.
"""

import pytest
import hmac
import hashlib
from pathlib import Path
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.main import app
from app.tools.terminal_tools import classify_command
from app.tools.file_ops import build_diff_preview
from app.security.path_security import is_sensitive_path
from app.core.network_security import is_safe_url, validate_safe_url


class TestS2SensitiveFileRegression:
    def test_s2_terminal_commands_cannot_read_sensitive_files_without_confirmation(self):
        sensitive_cmds = [
            "cat .env",
            "type .env",
            "cat .env.local",
            "cat ~/.ssh/id_rsa",
            "type id_ed25519",
            "cat .git-credentials",
            "type .npmrc",
        ]
        for cmd in sensitive_cmds:
            res = classify_command(cmd)
            assert res.level in ("CONFIRM", "REJECTED", "DANGEROUS"), f"Command '{cmd}' classified as {res.level}"

    def test_s2_file_ops_refuses_sensitive_reads(self, tmp_path):
        sensitive_names = [".env", ".env.local", "id_rsa", "server.key", "cert.pem", ".npmrc", "jarvis_memory.db"]
        for name in sensitive_names:
            fake_f = tmp_path / name
            fake_f.write_text("secret_content=true", encoding="utf-8")
            with pytest.raises(PermissionError):
                build_diff_preview(str(fake_f), "new_content=false")


class TestS4SSRFAndRedirectRegression:
    def test_s4_ssrf_prohibited_ip_representations(self):
        blocked_targets = [
            "http://127.0.0.1/",
            "http://localhost:8000/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://[::ffff:7f00:1]/",
            "http://100.64.0.1/",
            "http://169.254.169.254/",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://0177.0.0.1/",
        ]
        for url in blocked_targets:
            safe, reason = is_safe_url(url, resolve_dns=False)
            assert safe is False, f"URL '{url}' was unexpectedly classified safe: {reason}"

    @pytest.mark.asyncio
    async def test_s4_ssrf_redirect_to_internal_ip_blocked(self):
        from app.tools.research_engine import fetch_page_content
        import urllib.error

        class Mock302(urllib.error.HTTPError):
            def __init__(self, location):
                self.code = 302
                self.headers = MagicMock()
                self.headers.get.return_value = location
                super().__init__("http://public.example.com", 302, "Found", self.headers, None)

        with patch("urllib.request.OpenerDirector.open", side_effect=Mock302("http://127.0.0.1:8000/api")):
            from app.core.network_security import is_safe_url as real_safe
            def allow_initiator(u, **kwargs):
                if "public.example.com" in u:
                    return True, "Safe"
                return real_safe(u, **kwargs)

            with patch("app.tools.research_engine.is_safe_url", side_effect=allow_initiator):
                _, _, status = await fetch_page_content("http://public.example.com")
                assert "blocked" in status


class TestS5AndroidLanAuthRegression:
    def test_s5_challenge_endpoint_hmac_proof(self, monkeypatch):
        import app.config as config
        monkeypatch.setattr(config, "API_KEY", "lan_test_secret_key_12345")
        client = TestClient(app)
        nonce = "11223344556677889900aabbccddeeff"
        resp = client.post("/api/auth/challenge", json={"nonce": nonce})
        assert resp.status_code == 200
        data = resp.json()
        assert "proof" in data
        expected_proof = hmac.new(b"lan_test_secret_key_12345", nonce.encode("utf-8"), hashlib.sha256).hexdigest()
        assert data["proof"] == expected_proof

    def test_s5_android_dart_client_code_invariants(self):
        dart_path = Path("android_companion/lib/services/backend_client.dart")
        assert dart_path.exists(), "backend_client.dart missing"
        src = dart_path.read_text(encoding="utf-8")

        # Discovery and challenge must never send bearer tokens
        assert "get(lanUri, headers: _buildHeaders(includeAuth: false))" in src
        assert "headers: _buildHeaders(includeAuth: false)" in src

        # Pre-identity server verification using HMAC-SHA256
        assert "verifyServerIdentity(" in src
        assert "Hmac(sha256" in src

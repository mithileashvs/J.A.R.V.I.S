"""
tests/security/test_phase1_security_remediation.py - Phase 1 Security Remediation Tests.

Tests:
1. S1: Host allowlist enforcement (rejects evil.com with or without Origin, rejects Origin==Host for untrusted Host).
2. S7: JARVIS_STRICT_AUTH rollout (log-only mode vs enforce mode) and JARVIS_REQUIRE_AUTH_ALWAYS defaults.
3. S8: Removal of mock/testclient inspection from production code (using clean dependency injection).
4. S9/S10: Static files commonpath traversal check and HMAC byte comparison.
"""

import pytest
import os
import inspect
from fastapi.testclient import TestClient
from app import main
from app.core import network_security
from app.ai import llm_orchestrator


class TestHostHeaderAndOriginValidation:
    def test_untrusted_host_without_origin_rejected_in_enforce_mode(self, monkeypatch):
        """Host: evil.com with no Origin must be rejected (400 or 403) when strict auth is enforced."""
        monkeypatch.setenv("JARVIS_STRICT_AUTH", "enforce")
        client = TestClient(main.app)
        resp = client.get("/status", headers={"Host": "evil.com"})
        assert resp.status_code in (400, 403), f"Expected 400 or 403, got {resp.status_code}"

    def test_untrusted_host_with_matching_origin_rejected(self, monkeypatch):
        """Origin == Host must not be accepted if Host is untrusted (DNS rebinding / spoofing attack)."""
        monkeypatch.setenv("JARVIS_STRICT_AUTH", "enforce")
        client = TestClient(main.app)
        resp = client.get("/status", headers={"Host": "evil.com", "Origin": "http://evil.com"})
        assert resp.status_code in (400, 403), f"Expected 400 or 403, got {resp.status_code}"

    def test_trusted_host_accepted(self, monkeypatch):
        """127.0.0.1 and localhost must always be accepted."""
        monkeypatch.setenv("JARVIS_STRICT_AUTH", "enforce")
        client = TestClient(main.app)
        resp_local = client.get("/status", headers={"Host": "localhost:8000"})
        assert resp_local.status_code == 200

        resp_ip = client.get("/status", headers={"Host": "127.0.0.1:8000"})
        assert resp_ip.status_code == 200

    def test_strict_auth_log_only_mode(self, monkeypatch, caplog):
        """In log-only mode, untrusted Host logs a warning but is not blocked."""
        monkeypatch.setenv("JARVIS_STRICT_AUTH", "log-only")
        client = TestClient(main.app)
        resp = client.get("/status", headers={"Host": "evil.com"})
        assert resp.status_code == 200
        # Verify log output records the warning
        assert any("evil.com" in rec.message for rec in caplog.records)


class TestAuthAlwaysAndMockRemoval:
    def test_mock_artifacts_removed_from_network_security(self):
        """Production network_security.py must not contain test-mock inspection or 'testclient' loopback."""
        src = inspect.getsource(network_security)
        assert "assert_called" not in src
        assert "_mock_name" not in src
        assert '"testclient"' not in src
        assert "'testclient'" not in src

    def test_mock_artifacts_removed_from_llm_orchestrator(self):
        """Production llm_orchestrator.py must not import or check unittest.mock.Mock."""
        src = inspect.getsource(llm_orchestrator)
        assert "from unittest.mock import Mock" not in src
        assert "isinstance(ollama.chat, Mock)" not in src

    def test_dependency_injection_llm_orchestrator(self):
        """Orchestrator provides set_chat_caller for explicit test dependency injection."""
        assert hasattr(llm_orchestrator, "set_chat_caller")

        # Test clean injection
        called = False
        def dummy_caller(**kwargs):
            nonlocal called
            called = True
            return {"message": {"content": "injected"}}

        llm_orchestrator.set_chat_caller(dummy_caller)
        try:
            res = llm_orchestrator._chat_call(None, model="test", messages=[])
            assert called is True
            assert res["message"]["content"] == "injected"
        finally:
            llm_orchestrator.set_chat_caller(None)

    def test_auth_always_default_when_lan_enabled(self, monkeypatch):
        """JARVIS_REQUIRE_AUTH_ALWAYS must default to True when ENABLE_LAN is True."""
        monkeypatch.delenv("JARVIS_REQUIRE_AUTH_ALWAYS", raising=False)
        import app.config as cfg
        monkeypatch.setattr(cfg, "ENABLE_LAN", True)
        from app.core.network_security import _is_auth_always_required
        assert _is_auth_always_required() is True


class TestPathTraversalAndHmac:
    def test_static_files_commonpath_enforced(self):
        """NoCacheStaticFiles path traversal must enforce os.path.commonpath."""
        src = inspect.getsource(main.NoCacheStaticFiles)
        assert "commonpath" in src

    def test_hmac_compare_digest_bytes_used(self):
        """compare_digest must be invoked on encoded bytes."""
        src = inspect.getsource(network_security._is_request_authenticated)
        assert ".encode(" in src

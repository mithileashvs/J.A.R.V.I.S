"""
Regression and security verification tests for Phase 1:
- Phase 1A: Default localhost binding, authenticated opt-in LAN mode,
  explicit CORS allowlist, REST & WebSocket authentication.
- Phase 1B: Safe argument-list application launching (shell=False),
  executable resolution, paths with spaces, metacharacter neutralization.
- Phase 1C: Missing dependency validation (pymupdf, send2trash).
- Phase 1D: Orchestrator model override reconciliation.
"""

import os
import hmac
import shutil
import subprocess
from unittest.mock import patch, MagicMock, AsyncMock

import pytest
from fastapi.testclient import TestClient


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1A: Configuration, Fail-Closed Startup, and Binding
# ─────────────────────────────────────────────────────────────────────────────

class TestPhase1AConfiguration:
    def test_default_binding_is_localhost(self, monkeypatch):
        monkeypatch.delenv("JARVIS_ENABLE_LAN", raising=False)
        import config
        import importlib
        importlib.reload(config)
        assert config.ENABLE_LAN is False
        assert config.BACKEND_HOST == "127.0.0.1"

    def test_lan_mode_without_key_fails_closed(self, monkeypatch):
        monkeypatch.setenv("JARVIS_ENABLE_LAN", "true")
        monkeypatch.delenv("JARVIS_API_KEY", raising=False)
        monkeypatch.delenv("JARVIS_API_TOKEN", raising=False)
        import config
        import importlib
        with pytest.raises(ValueError) as excinfo:
            importlib.reload(config)
        assert "JARVIS_ENABLE_LAN is true but JARVIS_API_KEY is not set" in str(excinfo.value)

    def test_lan_mode_with_short_key_fails_closed(self, monkeypatch):
        monkeypatch.setenv("JARVIS_ENABLE_LAN", "true")
        monkeypatch.setenv("JARVIS_API_KEY", "too-short")
        import config
        import importlib
        with pytest.raises(ValueError) as excinfo:
            importlib.reload(config)
        assert "shorter than 16 characters" in str(excinfo.value)

    def test_lan_mode_never_exposes_token_in_error_message(self, monkeypatch):
        secret_token = "secret12345"
        monkeypatch.setenv("JARVIS_ENABLE_LAN", "true")
        monkeypatch.setenv("JARVIS_API_KEY", secret_token)
        import config
        import importlib
        with pytest.raises(ValueError) as excinfo:
            importlib.reload(config)
        assert secret_token not in str(excinfo.value)

    def test_lan_mode_with_valid_key_binds_to_all_interfaces(self, monkeypatch):
        monkeypatch.setenv("JARVIS_ENABLE_LAN", "true")
        monkeypatch.setenv("JARVIS_API_KEY", "a-secure-token-with-sufficient-length-32chars")
        import config
        import importlib
        importlib.reload(config)
        assert config.ENABLE_LAN is True
        assert config.BACKEND_HOST == "0.0.0.0"

    def test_env_var_precedence_and_lan_disabled_binding(self, monkeypatch):
        monkeypatch.setenv("JARVIS_ENABLE_LAN", "false")
        import config
        import importlib
        importlib.reload(config)
        assert config.ENABLE_LAN is False
        assert config.BACKEND_HOST == "127.0.0.1"

    def test_cors_allowlist_does_not_contain_wildcard(self):
        import config
        assert "*" not in config.ALLOWED_ORIGINS
        assert "http://localhost:8000" in config.ALLOWED_ORIGINS
        assert "http://127.0.0.1:8000" in config.ALLOWED_ORIGINS


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1A: REST Endpoint Authentication & CORS Protection
# ─────────────────────────────────────────────────────────────────────────────

class TestPhase1ARESTProtection:
    @pytest.fixture(autouse=True)
    def setup_config(self, monkeypatch, tmp_path):
        monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "test_sec.db"))
        monkeypatch.delenv("JARVIS_ENABLE_LAN", raising=False)
        monkeypatch.setenv("JARVIS_API_KEY", "valid-test-token-at-least-16-chars-long")
        from memory import init_db
        init_db()

    def test_public_status_endpoint_accessible_without_auth(self):
        import main
        client = TestClient(main.app)
        res = client.get("/status")
        assert res.status_code == 200
        assert "backend" in res.json()

    def test_public_api_endpoint_accessible_without_auth(self):
        import main
        client = TestClient(main.app)
        res = client.get("/api")
        assert res.status_code == 200

    def test_public_voice_ready_get_accessible_without_auth(self):
        import main
        client = TestClient(main.app)
        res = client.get("/voice/ready")
        assert res.status_code == 200

    def test_disallowed_origin_rejected_with_403(self):
        import main
        client = TestClient(main.app)
        res = client.get(
            "/status",
            headers={"Origin": "http://malicious-attacker-site.com"},
        )
        assert res.status_code == 403
        assert "Forbidden" in res.text

    def test_protected_endpoints_require_auth_in_lan_mode(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", "valid-test-token-at-least-16-chars-long")
        client = TestClient(main.app, client=("192.168.1.105", 54321))

        # Unauthenticated request from remote client to /history
        res = client.get("/history")
        assert res.status_code == 401
        assert "Unauthorized" in res.text

        # Unauthenticated request to /tools/run
        res = client.post("/tools/run", json={"tool": "get_weather", "args": {"city": "London"}})
        assert res.status_code == 401

        # Unauthenticated request to /chat
        res = client.post("/chat", json={"message": "hello"})
        assert res.status_code == 401

    def test_invalid_bearer_token_rejected_with_401(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", "valid-test-token-at-least-16-chars-long")
        client = TestClient(main.app, client=("192.168.1.105", 54321))

        res = client.get(
            "/history",
            headers={"Authorization": "Bearer wrong-token-1234567890"},
        )
        assert res.status_code == 401
        assert "Unauthorized" in res.text

    def test_valid_bearer_token_accepted_in_lan_mode(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)
        client = TestClient(main.app, client=("192.168.1.105", 54321))

        res = client.get(
            "/history",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200

    def test_remote_client_cannot_spoof_loopback_via_x_forwarded_for(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", "valid-test-token-at-least-16-chars-long")
        # Direct remote TCP client attempts to spoof loopback via X-Forwarded-For
        client = TestClient(main.app, client=("192.168.1.105", 54321))
        res = client.get("/history", headers={"X-Forwarded-For": "127.0.0.1"})
        assert res.status_code == 401
        assert "Unauthorized" in res.text

    def test_rest_rejects_credentials_in_url_query_parameters(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", "valid-test-token-at-least-16-chars-long")
        client = TestClient(main.app, client=("192.168.1.105", 54321))
        res = client.get("/status?token=valid-test-token-at-least-16-chars-long")
        assert res.status_code == 400
        assert "Credentials in URL query parameters are forbidden" in res.text

    def test_localhost_unauthenticated_request_allowed_when_lan_disabled(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", False)
        client = TestClient(main.app, client=("127.0.0.1", 54321))

        res = client.get("/history")
        assert res.status_code == 200

    def test_private_lan_origin_allowed_when_lan_mode_enabled(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)
        client = TestClient(main.app, client=("192.168.1.105", 54321))

        # Origin from private network IP on port 8000
        res = client.get(
            "/status",
            headers={"Origin": "http://192.168.1.105:8000"},
        )
        assert res.status_code == 200
        assert res.json()["backend"] == "online"

    def test_private_lan_origin_rejected_when_lan_mode_disabled(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", False)
        client = TestClient(main.app, client=("127.0.0.1", 54321))

        res = client.get(
            "/status",
            headers={"Origin": "http://192.168.1.105:8000"},
        )
        assert res.status_code == 403
        assert "Forbidden" in res.text

    def test_malicious_origin_rejected_even_in_lan_mode(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)
        client = TestClient(main.app, client=("192.168.1.105", 54321))

        res = client.get(
            "/status",
            headers={
                "Origin": "http://malicious-attacker-site.com",
                "Authorization": f"Bearer {token}",
            },
        )
        assert res.status_code == 403
        assert "Forbidden" in res.text

    def test_auth_verify_endpoint_success_with_valid_token(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)
        client = TestClient(main.app, client=("192.168.1.105", 54321))

        res = client.get(
            "/api/auth/verify",
            headers={
                "Authorization": f"Bearer {token}",
                "Origin": "http://192.168.1.105:8000",
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["authenticated"] is True
        assert data["lan_enabled"] is True

    def test_auth_verify_endpoint_rejects_missing_token_in_lan_mode(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", "valid-test-token-at-least-16-chars-long")
        client = TestClient(main.app, client=("192.168.1.105", 54321))

        res = client.get("/api/auth/verify")
        assert res.status_code == 401
        assert "Unauthorized" in res.text

    def test_auth_verify_endpoint_rejects_missing_token_on_loopback(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", "valid-test-token-at-least-16-chars-long")
        client = TestClient(main.app, client=("127.0.0.1", 54321))

        res = client.get("/api/auth/verify")
        assert res.status_code == 401
        assert "Unauthorized" in res.text


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1A: WebSocket Authentication Protection
# ─────────────────────────────────────────────────────────────────────────────

class TestPhase1AWebSocketProtection:
    @pytest.fixture(autouse=True)
    def setup_config(self, monkeypatch, tmp_path):
        monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "test_sec_ws.db"))
        from memory import init_db
        init_db()

    def test_websocket_disallowed_origin_rejected(self, monkeypatch):
        import main
        client = TestClient(main.app)
        with pytest.raises(Exception):
            with client.websocket_connect(
                "/ws/conversation",
                headers={"Origin": "http://evil-origin.com"},
            ) as ws:
                pass

    def test_websocket_requires_auth_for_remote_client_in_lan_mode(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)

        client = TestClient(main.app)

        # Test connecting with invalid token -> rejected
        with client.websocket_connect("/ws/conversation", headers={"X-Forwarded-For": "192.168.1.88"}) as ws:
            ws.send_json({"type": "auth", "token": "wrong-token"})
            msg = ws.receive_json()
            assert msg.get("type") == "auth_error"

    def test_websocket_authenticates_successfully_with_valid_token(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)

        client = TestClient(main.app)

        with client.websocket_connect("/ws/conversation", headers={"X-Forwarded-For": "192.168.1.88"}) as ws:
            ws.send_json({"type": "auth", "token": token})
            msg = ws.receive_json()
            assert msg.get("type") == "auth_success"
            connected_msg = ws.receive_json()
            assert connected_msg.get("type") == "connected"

    def test_websocket_rejects_credentials_in_url_query_parameters(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)

        client = TestClient(main.app)
        with pytest.raises(Exception):
            with client.websocket_connect(f"/ws/conversation?token={token}") as ws:
                pass

    def test_websocket_authenticates_via_handshake_bearer_header(self, monkeypatch):
        import main
        import config
        token = "valid-test-token-at-least-16-chars-long"
        monkeypatch.setattr(config, "ENABLE_LAN", True)
        monkeypatch.setattr(config, "API_KEY", token)

        client = TestClient(main.app)
        with client.websocket_connect(
            "/ws/conversation",
            headers={"Authorization": f"Bearer {token}", "X-Forwarded-For": "192.168.1.88"}
        ) as ws:
            connected_msg = ws.receive_json()
            assert connected_msg.get("type") == "connected"

    def test_websocket_localhost_connects_without_auth_when_lan_disabled(self, monkeypatch):
        import main
        import config
        monkeypatch.setattr(config, "ENABLE_LAN", False)

        client = TestClient(main.app, client=("127.0.0.1", 50000))

        with client.websocket_connect("/ws/conversation") as ws:
            connected_msg = ws.receive_json()
            assert connected_msg.get("type") == "connected"


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1B: Safe Application Launching (shell=False, Argument Lists, Spaces)
# ─────────────────────────────────────────────────────────────────────────────

class TestPhase1BApplicationLaunchSafety:
    def test_open_application_uses_shell_false(self):
        import tools
        with patch.object(tools.subprocess, "Popen", return_value=MagicMock()) as mock_popen, \
             patch.object(tools, "_running_process_names", side_effect=[set(), {"notepad.exe"}]), \
             patch.object(tools.platform, "system", return_value="Windows"):
            msg = tools._do_open_application("notepad")
            assert mock_popen.called
            _, kwargs = mock_popen.call_args
            assert kwargs.get("shell") is False

    def test_open_application_receives_argument_list_not_string(self):
        import tools
        with patch.object(tools.subprocess, "Popen", return_value=MagicMock()) as mock_popen, \
             patch.object(tools, "_running_process_names", side_effect=[set(), {"notepad.exe"}]), \
             patch.object(tools.platform, "system", return_value="Windows"):
            tools._do_open_application("notepad")
            args, _ = mock_popen.call_args
            cmd_arg = args[0]
            assert isinstance(cmd_arg, list)
            assert len(cmd_arg) >= 1

    def test_open_application_handles_paths_with_spaces_safely(self, tmp_path):
        import tools
        folder_with_spaces = tmp_path / "My Folder With Spaces"
        folder_with_spaces.mkdir()
        target_path = str(folder_with_spaces)

        with patch.object(tools.subprocess, "Popen", return_value=MagicMock()) as mock_popen, \
             patch.object(tools, "_running_process_names", side_effect=[set(), {"code.exe"}]), \
             patch.object(tools.platform, "system", return_value="Windows"):
            msg = tools._do_open_application(f'vs code "{target_path}"')
            assert mock_popen.called
            args, kwargs = mock_popen.call_args
            assert kwargs.get("shell") is False
            cmd_list = args[0]
            assert target_path in cmd_list

    def test_open_application_neutralizes_shell_metacharacters(self, tmp_path):
        import tools
        # A file with metacharacters in its name on disk
        safe_file = tmp_path / "normal_file.txt"
        safe_file.write_text("hello")
        target_path = str(safe_file)

        # Attempt command injection in the target path
        injected = f'{target_path} & calc.exe | echo 123'
        # Since injected does not exist on disk, it must be rejected
        msg = tools._do_open_application(f"notepad {injected}")
        assert "doesn't exist" in msg or "invalid" in msg

    def test_open_application_rejects_control_characters(self):
        import tools
        msg = tools._do_open_application("notepad test\x00injection")
        assert "invalid characters" in msg or "doesn't exist" in msg

    def test_executable_resolution_finds_system_binaries(self):
        import tools
        # notepad, calc, or explorer should resolve to a real binary path
        resolved_notepad = tools._resolve_executable("notepad")
        assert resolved_notepad is not None
        assert os.path.exists(resolved_notepad)


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1C: Dependencies Validation
# ─────────────────────────────────────────────────────────────────────────────

class TestPhase1CDependencies:
    def test_pymupdf_is_importable(self):
        import fitz
        import pymupdf
        assert fitz is not None
        assert pymupdf is not None

    def test_send2trash_is_importable(self):
        import send2trash
        assert hasattr(send2trash, "send2trash")


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1D: Orchestrator Model Override Reconciliation
# ─────────────────────────────────────────────────────────────────────────────

class TestPhase1DOrchestratorReconciliation:
    def test_core_and_root_orchestrator_are_identical(self):
        with open("core/llm_orchestrator.py", "r", encoding="utf-8") as f1, \
             open("llm_orchestrator.py", "r", encoding="utf-8") as f2:
            assert f1.read() == f2.read()

    def test_orchestrator_run_forwards_model_override(self):
        from core import llm_orchestrator
        captured = {}

        def mock_call_model(system_prompt, messages, user_message, model=None):
            captured["system_prompt"] = system_prompt
            captured["model"] = model
            return "response with custom model"

        with patch.object(llm_orchestrator, "_call_model", side_effect=mock_call_model):
            res = llm_orchestrator.run(
                task_system_prompt="Test sys",
                user_message="Hello",
                history=[],
                model="qwen2.5-coder:7b",
            )
            assert res == "response with custom model"
            assert captured["model"] == "qwen2.5-coder:7b"

    def test_orchestrator_run_preserves_default_model_when_unspecified(self):
        from core import llm_orchestrator
        captured = {}

        def mock_call_model(system_prompt, messages, user_message, model=None):
            captured["model"] = model
            return "default model response"

        with patch.object(llm_orchestrator, "_call_model", side_effect=mock_call_model):
            res = llm_orchestrator.run(
                task_system_prompt="Test sys",
                user_message="Hello",
                history=[],
            )
            assert res == "default model response"
            assert captured["model"] is None

    def test_unsupported_application_reports_not_configured(self):
        import tools
        msg = tools._do_open_application("nonexistent_random_program_xyz")
        assert "isn't configured in my launch list" in msg

    def test_permission_level_remains_confirm(self):
        from tool_registry import tool_registry
        from permissions import PermissionLevel
        tool = tool_registry.get("open_application")
        assert tool is not None
        # All application launches enforce user confirmation via CONFIRM gate
        assert tool.permission == PermissionLevel.CONFIRM
        assert tool.dynamic_classifier({"app_name": "calc"})[0] == PermissionLevel.CONFIRM
        assert tool.dynamic_classifier({"app_name": "unknown_app_xyz"})[0] == PermissionLevel.CONFIRM

    def test_lan_security_documentation_exists(self):
        assert os.path.exists("docs/LAN_SECURITY.md")
        content = open("docs/LAN_SECURITY.md", encoding="utf-8").read()
        assert "JARVIS_ENABLE_LAN" in content
        assert "Private" in content
        assert "New-NetFirewallRule" in content

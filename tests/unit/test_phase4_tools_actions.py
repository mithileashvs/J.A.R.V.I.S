"""
Unit tests for Phase 4: Tools, Actions, Execution Reliability & Security Hardening.
"""

import asyncio
import os
import tempfile
import pytest

from app.tools.action_lifecycle import (
    ActionLifecycleManager,
    ActionRecord,
    ActionState,
    action_lifecycle,
    redact_sensitive_data,
)
from app.tools.permissions import PermissionLevel, permission_manager
from app.tools.tool_registry import ToolRegistry, ToolSpec, tool_registry
from app.tools import file_ops, terminal_tools, tools


@pytest.fixture(autouse=True)
def clean_state():
    action_lifecycle.clear()
    permission_manager.clear_all_pending()
    yield
    action_lifecycle.clear()
    permission_manager.clear_all_pending()


# =====================================================================
# 1. Action Lifecycle State Machine & Idempotency Tests
# =====================================================================

@pytest.mark.asyncio
async def test_action_lifecycle_state_transitions():
    """Verify state transitions and audit logging across full lifecycle."""
    mgr = ActionLifecycleManager()
    rec = mgr.create_action("test_tool", {"arg1": "value1"}, operation_id="op_123")
    assert rec.state == ActionState.RECEIVED
    assert rec.operation_id == "op_123"

    mgr.transition(rec.action_id, ActionState.VALIDATED, detail="Passed schema checks")
    assert rec.state == ActionState.VALIDATED

    mgr.transition(rec.action_id, ActionState.EXECUTING, detail="Running handler")
    assert rec.state == ActionState.EXECUTING

    mgr.transition(rec.action_id, ActionState.SUCCEEDED, detail="Done", result={"output": "ok"})
    assert rec.state == ActionState.SUCCEEDED
    assert rec.result == {"output": "ok"}
    assert rec.execution_time_ms >= 0.0

    history = rec.history
    assert len(history) == 4
    assert history[0]["state"] == ActionState.RECEIVED.value
    assert history[3]["to_state"] == ActionState.SUCCEEDED.value

    # Verify audit log
    audit = mgr.get_audit_trail()
    assert len(audit) == 1
    assert audit[0]["action_id"] == rec.action_id
    assert audit[0]["terminal_state"] == ActionState.SUCCEEDED.value


@pytest.mark.asyncio
async def test_action_lifecycle_confirmation_and_cancellation():
    """Verify AWAITING_CONFIRMATION transition and cancellation."""
    mgr = ActionLifecycleManager()
    rec = mgr.create_action("dangerous_tool", {"flag": True})
    mgr.transition(rec.action_id, ActionState.VALIDATED)
    mgr.transition(rec.action_id, ActionState.AWAITING_CONFIRMATION, detail="Needs approval", confirmation_id="conf_999")
    assert rec.state == ActionState.AWAITING_CONFIRMATION
    assert rec.confirmation_id == "conf_999"

    mgr.transition(rec.action_id, ActionState.CANCELLED, detail="User denied action")
    assert rec.state == ActionState.CANCELLED

    audit = mgr.get_audit_trail()
    assert len(audit) == 1
    assert audit[0]["terminal_state"] == ActionState.CANCELLED.value


@pytest.mark.asyncio
async def test_operation_id_idempotency_cache():
    """Verify that state-changing tool with operation_id returns cached result without re-executing."""
    calls = []

    def mock_handler(target: str) -> str:
        calls.append(target)
        return f"Executed for {target}"

    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="test_state_changer",
        description="State changer",
        permission=PermissionLevel.SAFE,
        handler=mock_handler,
    ))

    # First call with op_001
    res1 = await reg.run_tool("test_state_changer", {"target": "data1"}, operation_id="op_001")
    assert res1["status"] == "ok"
    assert res1["result"] == "Executed for data1"
    assert len(calls) == 1

    # Second call with same op_001
    res2 = await reg.run_tool("test_state_changer", {"target": "data1"}, operation_id="op_001")
    assert res2["status"] == "ok"
    assert res2["result"] == "Executed for data1"
    assert res2.get("idempotent_replay") is True
    # Handler was NOT called a second time
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_readonly_tools_never_duplicate_throttled():
    """Read-only tools must never be throttled or suppressed as duplicates."""
    calls = []

    def mock_reader() -> str:
        calls.append(1)
        return "data"

    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="read_file",
        description="Reader",
        permission=PermissionLevel.SAFE,
        handler=mock_reader,
    ))

    res1 = await reg.run_tool("read_file", {})
    res2 = await reg.run_tool("read_file", {})
    assert res1["status"] == "ok"
    assert res2["status"] == "ok"
    assert "duplicate_prevented" not in res2
    assert len(calls) == 2


# =====================================================================
# 2. Schema Validation & Argument Bounds Tests
# =====================================================================

@pytest.mark.asyncio
async def test_tool_schema_validation_rejects_invalid_args():
    """Verify tool parameter validation catches extra or missing arguments and bad types."""
    def test_handler(required_param: str, optional_param: str = "default"):
        return required_param

    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="test_schema",
        description="Schema tester",
        permission=PermissionLevel.SAFE,
        handler=test_handler,
    ))

    # Missing required argument
    res1 = await reg.run_tool("test_schema", {})
    assert res1["status"] == "error"
    assert "missing required argument 'required_param'" in res1["message"]

    # Extra unexpected argument
    res2 = await reg.run_tool("test_schema", {"required_param": "val", "unknown_extra": 123})
    assert res2["status"] == "error"
    assert "unexpected argument(s)" in res2["message"]

    # Argument with null byte
    res3 = await reg.run_tool("test_schema", {"required_param": "val\x00evil"})
    assert res3["status"] == "error"
    assert "contains invalid null byte" in res3["message"]

    # Oversized string argument (>4000 chars)
    res4 = await reg.run_tool("test_schema", {"required_param": "A" * 5000})
    assert res4["status"] == "error"
    assert "exceeds maximum permitted length" in res4["message"]


# =====================================================================
# 3. Sensitive Data Redaction Tests
# =====================================================================

def test_sensitive_data_redaction():
    """Verify API keys, passwords, tokens and secrets are redacted."""
    raw = {
        "user": "alice",
        "api_key": "sk-1234567890abcdef",
        "password": "supersecretpassword",
        "nested": {
            "auth_token": "bearer xyz789",
            "private_key": "-----BEGIN RSA PRIVATE KEY-----",
            "normal_data": 42,
        },
        "list_items": [
            {"token": "tok_abc"},
            {"safe": "public_value"},
        ]
    }
    redacted = redact_sensitive_data(raw)
    assert redacted["user"] == "alice"
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["password"] == "[REDACTED]"
    assert redacted["nested"]["auth_token"] == "[REDACTED]"
    assert redacted["nested"]["private_key"] == "[REDACTED]"
    assert redacted["nested"]["normal_data"] == 42
    assert redacted["list_items"][0]["token"] == "[REDACTED]"
    assert redacted["list_items"][1]["safe"] == "public_value"


# =====================================================================
# 4. Workstation & Desktop Hardening Tests
# =====================================================================

def test_close_application_guards_critical_system_processes():
    """Critical Windows processes must be protected from termination."""
    for proc in ("explorer", "file explorer", "svchost", "csrss", "lsass", "winlogon", "services"):
        res = tools._do_close_application(proc)
        assert "critical system process" in res or "essential system process" in res or "cannot close" in res.lower()


def test_open_application_rejects_unmapped_app():
    """Opening an unmapped app must return an honest explanation."""
    res = tools._do_open_application("malicious_hacker_program_xyz")
    assert "isn't configured in my launch list" in res or "don't have a way to open" in res


def test_open_application_rejects_control_chars_in_target():
    """Opening an app with carriage returns, newlines or null bytes in target path must be rejected."""
    res = tools._do_open_application("vs code C:\\fake\x00bad")
    assert "invalid characters" in res or "doesn't exist" in res


def test_open_application_rejects_nonexistent_target_path():
    """Opening an app with a nonexistent path target must be rejected honestly."""
    res = tools._do_open_application("vs code C:\\nonexistent_project_dir_that_does_not_exist_12345")
    assert "doesn't exist" in res


# =====================================================================
# 5. Terminal Tool Hardening Tests
# =====================================================================

def test_terminal_command_classification():
    """Verify safe, confirm, dangerous, and injection command classifications."""
    # Safe commands
    assert terminal_tools.classify_command("git status").level == "SAFE"
    assert terminal_tools.classify_command("git log").level == "SAFE"
    assert terminal_tools.classify_command("python --version").level == "SAFE"
    assert terminal_tools.classify_command("dir").level == "SAFE"

    # Confirm commands
    assert terminal_tools.classify_command("pip install requests").level == "CONFIRM"
    assert terminal_tools.classify_command("npm install").level == "CONFIRM"
    assert terminal_tools.classify_command("pytest tests/").level == "CONFIRM"
    assert terminal_tools.classify_command("git commit").level == "CONFIRM"

    # Dangerous commands
    assert terminal_tools.classify_command("rm -rf /").level == "DANGEROUS"
    assert terminal_tools.classify_command("del /f /q test.txt").level == "DANGEROUS"
    assert terminal_tools.classify_command("git reset --hard HEAD~1").level == "DANGEROUS"
    assert terminal_tools.classify_command("git clean -fd").level == "DANGEROUS"

    # Injections / shell metacharacters rejected outright
    assert terminal_tools.classify_command("echo hello && rm -rf").level == "REJECTED"
    assert terminal_tools.classify_command("ls | grep secret").level == "REJECTED"
    assert terminal_tools.classify_command("cat file ; del other").level == "REJECTED"
    assert terminal_tools.classify_command("echo $(whoami)").level == "REJECTED"
    assert terminal_tools.classify_command("echo `whoami`").level == "REJECTED"
    assert terminal_tools.classify_command("echo hello > out.txt").level == "REJECTED"
    assert terminal_tools.classify_command("echo line1\necho line2").level == "REJECTED"
    assert terminal_tools.classify_command("echo bad\x00evil").level == "REJECTED"


# =====================================================================
# 6. File Operations & Path Traversal Hardening Tests
# =====================================================================

def test_list_directory_path_traversal_protection():
    """Verify directory traversal is prevented when allowed_root is set."""
    with tempfile.TemporaryDirectory() as tmpdir:
        sub = os.path.join(tmpdir, "subdir")
        os.makedirs(sub, exist_ok=True)

        # Within allowed root: works
        res = file_ops.list_directory(sub, allowed_root=tmpdir)
        assert res["path"] == os.path.abspath(sub)

        # Escapes allowed root: rejected with PermissionError
        with pytest.raises(PermissionError) as exc_info:
            file_ops.list_directory("..", allowed_root=sub)
        assert "traversal detected" in str(exc_info.value).lower()


def test_list_directory_sensitive_system_path_protection():
    """Accessing Windows sensitive directories must be rejected."""
    with pytest.raises(PermissionError) as exc_info:
        file_ops.list_directory("C:\\Windows\\System32\\config")
    assert "sensitive system path" in str(exc_info.value).lower()


def test_apply_fix_guards_sensitive_paths_and_backups():
    """apply_fix must reject sensitive system paths and create backups before write."""
    # Sensitive path rejection
    with pytest.raises(PermissionError):
        file_ops.apply_fix("C:\\Windows\\System32\\kernel32.dll", "evil content")

    # Null byte rejection
    with pytest.raises(ValueError):
        file_ops.apply_fix("test.txt", "evil\x00content")

    # Normal file modification creates backup and verifies
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".py") as f:
        f.write("# original python file\nx = 1\n")
        temp_path = f.name

    try:
        new_code = "# updated python file\nx = 2\n"
        res = file_ops.apply_fix(temp_path, new_code, description="update x")
        assert res.bytes_written == len(new_code.encode("utf-8"))
        assert os.path.exists(res.backup_path)
        with open(res.backup_path, "r", encoding="utf-8") as bf:
            assert "x = 1" in bf.read()
        with open(temp_path, "r", encoding="utf-8") as uf:
            assert "x = 2" in uf.read()
        assert res.verification["ran"] is True
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        if 'res' in locals() and os.path.exists(res.backup_path):
            os.remove(res.backup_path)

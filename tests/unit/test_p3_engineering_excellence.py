import os
import pytest
from app.memory.memory import get_connection, log_event, get_recent_events
from app.security.path_security import is_safe_file_path, validate_safe_path
from app.tools.file_ops import apply_fix


def test_sqlite_wal_mode_and_concurrency_settings():
    conn = get_connection()
    cursor = conn.cursor()
    # Check journal mode is WAL
    cursor.execute("PRAGMA journal_mode")
    row = cursor.fetchone()
    assert row[0].upper() == "WAL"

    # Check synchronous mode is NORMAL (1)
    cursor.execute("PRAGMA synchronous")
    row_sync = cursor.fetchone()
    assert row_sync[0] in (1, 2)  # NORMAL is 1, FULL is 2

    # Check busy timeout is set
    cursor.execute("PRAGMA busy_timeout")
    row_timeout = cursor.fetchone()
    assert int(row_timeout[0]) >= 5000
    conn.close()


def test_path_security_directory_traversal():
    # Null byte injection
    safe, msg = is_safe_file_path("project/main.py\x00.exe")
    assert safe is False
    assert "Null byte" in msg

    # Sensitive Windows OS paths
    safe_sys32, msg_sys32 = is_safe_file_path("C:\\Windows\\System32\\cmd.exe")
    assert safe_sys32 is False
    assert "protected operating system" in msg_sys32.lower()

    safe_syswow, _ = is_safe_file_path("C:\\Windows\\SysWOW64\\kernel32.dll")
    assert safe_syswow is False

    safe_winsxs, _ = is_safe_file_path("C:\\Windows\\WinSxS\\some_file.dll")
    assert safe_winsxs is False

    # Sensitive user credential files
    safe_ssh, msg_ssh = is_safe_file_path("C:\\Users\\USER\\.ssh\\id_rsa")
    assert safe_ssh is False
    assert "credential" in msg_ssh.lower()

    safe_aws, _ = is_safe_file_path("C:\\Users\\USER\\.aws\\credentials")
    assert safe_aws is False

    # Safe legitimate workspace files
    safe_ok, canonical = is_safe_file_path("app/main.py")
    assert safe_ok is True
    assert "main.py" in canonical

    with pytest.raises(PermissionError):
        validate_safe_path("C:\\Windows\\System32\\drivers\\etc\\hosts")


def test_apply_fix_respects_path_security(tmp_path):
    # Attempting to apply fix on system path raises PermissionError
    with pytest.raises(PermissionError):
        apply_fix("C:\\Windows\\System32\\drivers\\etc\\hosts", "evil content")

    # Legitimate file in tmp_path succeeds
    target_file = tmp_path / "app_code.py"
    target_file.write_text("x = 10\n", encoding="utf-8")

    result = apply_fix(str(target_file), "x = 20\n", description="Update x value")
    assert result.bytes_written > 0
    assert result.rolled_back is False
    assert target_file.read_text(encoding="utf-8") == "x = 20\n"


def test_observability_event_logging():
    log_event("telemetry_heartbeat", "P3 observability pipeline verified")
    events = get_recent_events(limit=10, event_type_prefix="telemetry_heartbeat")
    assert len(events) >= 1
    assert any("P3 observability" in e["message"] for e in events)

import pytest
from app.ai.responses import format_action_confirmation


def test_format_action_confirmation_requires_tool_result():
    """Verify ValueError is raised if tool_result is None (prevents unverified bare 'Done.')."""
    with pytest.raises(ValueError, match="verified tool execution result is required"):
        format_action_confirmation("open", target="Notepad", tool_result=None)


def test_format_action_confirmation_success():
    """Verify successful tool result produces concise affirmative confirmation."""
    outcome = {"status": "ok", "result": "Application opened successfully"}
    res = format_action_confirmation("open", target="Notepad", tool_result=outcome, session_id="test_sess_1")
    assert res in ("Done.", "All set.", "On it — done.")


def test_format_action_confirmation_blocked():
    """Verify blocked action returns policy blocked message, never 'Done.'."""
    outcome = {"status": "blocked", "message": "Disallowed application"}
    res = format_action_confirmation("open", target="cmd.exe", tool_result=outcome)
    assert "Cannot open that" in res
    assert "Disallowed application" in res
    assert "Done." not in res


def test_format_action_confirmation_pending_confirmation():
    """Verify pending confirmation status returns confirmation prompt."""
    outcome = {"status": "pending_confirmation", "message": "Confirmation needed before closing critical service."}
    res = format_action_confirmation("close", target="system_service", tool_result=outcome)
    assert "Confirmation needed" in res
    assert "Done." not in res


def test_format_action_confirmation_failure():
    """Verify failed status returns descriptive error, never 'Done.'."""
    outcome = {"status": "error", "message": "Process not found"}
    res = format_action_confirmation("close", target="phantom_app", tool_result=outcome)
    assert "Could not close phantom_app: Process not found" in res
    assert "Done." not in res


def test_format_action_confirmation_unavailable():
    """Verify available=False returns error message."""
    outcome = {"status": "ok", "available": False, "error": "Application binary missing"}
    res = format_action_confirmation("open", target="missing_app", tool_result=outcome)
    assert "Could not open missing_app" in res
    assert "Application binary missing" in res
    assert "Done." not in res

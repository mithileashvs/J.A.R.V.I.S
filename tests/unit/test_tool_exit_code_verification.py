"""
Tests for tool execution result verification and exit code checking (Sprint 1 Task 2B).
"""

import pytest
from unittest.mock import patch, AsyncMock
from app.tools.tool_registry import ToolRegistry, tool_registry, ToolSpec
from app.tools.permissions import PermissionLevel
from app.tools.action_lifecycle import action_lifecycle, ActionState
from app.pipeline import run_turn, ChatRequest


@pytest.mark.asyncio
async def test_tool_exit_code_zero_is_success():
    """Commands returning exit code 0 must be treated as success."""
    async def mock_tool_handler():
        return {
            "command": "python --version",
            "exit_code": 0,
            "stdout": "Python 3.12.0",
            "stderr": "",
        }

    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="test_zero_exit",
        description="test",
        permission=PermissionLevel.SAFE,
        handler=mock_tool_handler,
    ))

    result = await reg.run_tool("test_zero_exit", {})
    assert result["status"] == "ok"
    assert result["result"]["exit_code"] == 0
    assert result["result"]["stdout"] == "Python 3.12.0"


@pytest.mark.asyncio
async def test_tool_exit_code_nonzero_is_failure():
    """Commands returning exit code 1, 2, 127, etc. must be treated as failure."""
    for code in (1, 2, 127):
        async def mock_fail_handler(c=code):
            return {
                "command": f"exit {c}",
                "exit_code": c,
                "stdout": "",
                "stderr": f"Error occurred with code {c}",
            }

        reg = ToolRegistry()
        t_name = f"test_fail_exit_{code}"
        reg.register(ToolSpec(
            name=t_name,
            description="test fail",
            permission=PermissionLevel.SAFE,
            handler=mock_fail_handler,
        ))

        result = await reg.run_tool(t_name, {})
        assert result["status"] == "error"
        assert result["exit_code"] == code
        assert f"exit code {code}" in result["message"]
        assert result["result"]["stderr"] == f"Error occurred with code {code}"

        # Verify action lifecycle transitioned to FAILED
        act_id = result.get("action_id")
        if act_id:
            rec = action_lifecycle.get_action(act_id)
            assert rec.state == ActionState.FAILED


@pytest.mark.asyncio
async def test_tool_exit_code_zero_with_stderr_is_success():
    """Commands that write to stderr but exit 0 must be treated as successes."""
    async def mock_stderr_success():
        return {
            "command": "tool_with_warnings",
            "exit_code": 0,
            "stdout": "Normal output",
            "stderr": "Warning: deprecation notice",
        }

    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="test_stderr_ok",
        description="test",
        permission=PermissionLevel.SAFE,
        handler=mock_stderr_success,
    ))

    result = await reg.run_tool("test_stderr_ok", {})
    assert result["status"] == "ok"
    assert result["result"]["exit_code"] == 0
    assert result["result"]["stderr"] == "Warning: deprecation notice"


@pytest.mark.asyncio
async def test_pipeline_terminal_command_success_formatting():
    """Pipeline formats successful commands with COMMAND, EXIT CODE, and DIAGNOSTICS if stderr present."""
    with patch("app.tools.tool_registry.tool_registry.run_tool", new_callable=AsyncMock) as mock_rt:
        mock_rt.return_value = {
            "status": "ok",
            "result": {
                "command": "git status",
                "exit_code": 0,
                "stdout": "On branch main\nnothing to commit",
                "stderr": "warning: CRLF will be replaced",
            },
        }

        req = ChatRequest(message="run `git status`", session_id="test_term_success")
        res = await run_turn(req)

        assert "COMMAND\ngit status" in res.response
        assert "EXIT CODE\n0" in res.response
        assert "OUTPUT\nOn branch main" in res.response
        assert "DIAGNOSTICS\nwarning: CRLF will be replaced" in res.response
        # Ensure it didn't fabricate an ERROR header for stderr when exit code is 0
        assert "ERROR\nwarning:" not in res.response


@pytest.mark.asyncio
async def test_pipeline_terminal_command_failure_formatting():
    """Pipeline formats failed commands with COMMAND FAILED, preserving stdout and stderr."""
    with patch("app.tools.tool_registry.tool_registry.run_tool", new_callable=AsyncMock) as mock_rt:
        mock_rt.return_value = {
            "status": "error",
            "exit_code": 2,
            "message": "Command failed with exit code 2",
            "result": {
                "command": "pytest non_existent_file.py",
                "exit_code": 2,
                "stdout": "collected 0 items / 1 error",
                "stderr": "ERROR: file not found: non_existent_file.py",
            },
        }

        req = ChatRequest(message="run `pytest non_existent_file.py`", session_id="test_term_fail")
        res = await run_turn(req)

        assert "COMMAND FAILED (exit code 2)" in res.response
        assert "OUTPUT\ncollected 0 items" in res.response
        assert "ERROR\nERROR: file not found" in res.response
        # Must not claim success
        assert "EXIT CODE\n0" not in res.response

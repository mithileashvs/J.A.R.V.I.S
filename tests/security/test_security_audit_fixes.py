import os
import pytest
from unittest.mock import patch, MagicMock

import tool_registry
from tool_registry import PermissionLevel
import tools
import code_task
from workflow_engine import Workflow, WorkflowStep


def test_send_email_requires_confirmation_with_draft():
    """Finding 8: send_email requires explicit user confirmation displaying draft details."""
    spec = tool_registry.tool_registry.get("send_email")
    assert spec is not None
    assert spec.permission == PermissionLevel.CONFIRM
    assert spec.dynamic_classifier is not None
    lvl, reason = spec.dynamic_classifier({
        "to_email": "colleague@example.com",
        "subject": "Project Status",
        "message": "The deployment succeeded.",
        "cc_email": "lead@example.com",
    })
    assert lvl == PermissionLevel.CONFIRM
    assert "colleague@example.com" in reason
    assert "lead@example.com" in reason
    assert "Project Status" in reason
    assert "The deployment succeeded." in reason


@pytest.mark.asyncio
async def test_do_send_email_requires_valid_recipient():
    """Finding 8: _do_send_email rejects invalid recipient or empty subject/body."""
    resp = await tools._do_send_email("invalid-email", "Subject", "Body")
    assert "invalid recipient" in resp.lower()


def test_open_website_requires_confirm():
    """DEF-SEC-02: open_website is registered with PermissionLevel.CONFIRM."""
    spec = tool_registry.tool_registry.get("open_website")
    assert spec is not None
    assert spec.permission == PermissionLevel.CONFIRM


def test_open_website_url_scheme_validation():
    """DEF-SEC-02: _validate_url permits http/https and strictly rejects dangerous schemes."""
    assert tools._validate_url("https://github.com") == "https://github.com"
    assert tools._validate_url("http://localhost:8000") == "http://localhost:8000"

    # Dangerous / disallowed schemes
    assert tools._validate_url("file:///C:/Windows/System32/calc.exe") is None
    assert tools._validate_url("javascript:alert(1)") is None
    assert tools._validate_url("data:text/html,hello") is None
    assert tools._validate_url("chrome://settings") is None
    assert tools._validate_url("powershell -c ls") is None


@pytest.mark.asyncio
async def test_code_task_model_fallback_when_empty():
    """DEF-CODE-01: code_task._generate_code does not crash with empty string when CODING_MODEL is unset."""
    steps = code_task._build_steps()
    wf = Workflow(
        id="test-code-wf",
        kind="code_task",
        user_request="write a python hello world function",
        goal="write python code",
        steps=steps,
    )

    with patch("config.CODING_MODEL", ""), patch("ollama.chat") as mock_chat:
        mock_chat.return_value = {
            "message": {"content": "```python\ndef hello():\n    return 'hello world'\n```"}
        }
        res = await code_task._generate_code(wf, steps[0])

        assert mock_chat.called
        call_kwargs = mock_chat.call_args[1]
        model_passed = call_kwargs.get("model")
        # Model passed must NOT be empty string
        assert model_passed != ""
        assert len(model_passed) > 0
        assert res.verified_success is not False

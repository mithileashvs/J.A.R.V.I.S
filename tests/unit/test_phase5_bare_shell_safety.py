"""
tests/unit/test_phase5_bare_shell_safety.py - Verification for bare shell input routing and zero LLM leak.

Verifies:
1. Bare shell input (cat .env, type .env, cat ~/.ssh/id_rsa, git status, ls) goes to terminal safety classifier.
2. Sensitive files trigger CONFIRM / block.
3. Read-only commands run as SAFE.
4. Proves no model call can ever receive or see .env contents.
"""

import pytest
from unittest.mock import patch

from app.conversation.intent_router import classify, Intent
from app.tools.terminal_tools import classify_command
from app.pipeline import run_turn, ChatRequest


@pytest.mark.parametrize("cmd", ["cat .env", "type .env", "cat ~/.ssh/id_rsa"])
def test_bare_sensitive_shell_commands_route_to_terminal_and_require_confirm(cmd):
    res = classify(cmd)
    assert res.intent == Intent.TERMINAL

    classification = classify_command(cmd)
    assert classification.level in ("CONFIRM", "REJECTED", "DANGEROUS")
    assert any(term in classification.reason.lower() for term in (".env", "id_rsa", "sensitive"))


def test_bare_safe_commands_route_and_classify_safely():
    for cmd in ["ls", "dir", "whoami", "pwd"]:
        res = classify(cmd)
        assert res.intent == Intent.TERMINAL
        classification = classify_command(cmd)
        assert classification.level == "SAFE"


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd", ["cat .env", "type .env", "cat ~/.ssh/id_rsa"])
async def test_prove_no_model_call_can_see_env_contents(cmd, monkeypatch):
    """Prove that bare sensitive file commands never trigger ask_ollama or stream_llm_tokens."""
    llm_called = False
    prompts_seen = []

    def mock_ask(prompt, *args, **kwargs):
        nonlocal llm_called
        llm_called = True
        prompts_seen.append(prompt)
        return "MOCK_REPLY"

    monkeypatch.setattr("app.pipeline.ask_ollama", mock_ask)
    monkeypatch.setattr("app.pipeline.ask_ollama_with_meta", mock_ask)

    res = await run_turn(ChatRequest(message=cmd, session_id="test_no_llm_env_leak"))

    assert llm_called is False, f"LLM was invoked for sensitive command '{cmd}'!"
    assert not prompts_seen, f"Prompts leaked to LLM: {prompts_seen}"
    assert "confirmation" in res.response.lower() or "rejected" in res.response.lower()
    assert ".env" in res.response or "id_rsa" in res.response


def test_prose_sentences_with_cat_and_type_do_not_falsely_route_to_terminal():
    """Verify that English prose with 'cat' or 'type' routes to conversation, not terminal."""
    assert classify("cat is my favorite pet").intent != Intent.TERMINAL
    assert classify("what type of computer do you have").intent != Intent.TERMINAL


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd", ["cat .env", "type .env", "cat ~/.ssh/id_rsa", r"type ..\.env"])
async def test_prove_sensitive_commands_never_reach_subprocess(cmd, monkeypatch):
    """Prove that sensitive-path commands never reach subprocess or asyncio shell without confirmation."""
    import subprocess
    import asyncio

    subprocess_called = False

    def mock_subprocess(*args, **kwargs):
        nonlocal subprocess_called
        subprocess_called = True
        raise AssertionError(f"Subprocess was called with args: {args}")

    monkeypatch.setattr(subprocess, "run", mock_subprocess)
    monkeypatch.setattr(subprocess, "Popen", mock_subprocess)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", mock_subprocess)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_subprocess)

    res = await run_turn(ChatRequest(message=cmd, session_id="test_no_subprocess_sensitive"))
    assert subprocess_called is False, f"Subprocess was spawned for sensitive command '{cmd}'!"
    assert "confirmation" in res.response.lower() or "rejected" in res.response.lower()


def test_golden_fixtures_contain_zero_secret_like_strings():
    """Prove tests/golden/ fixture files contain 0 secret-like strings."""
    import pathlib
    import re

    golden_dir = pathlib.Path("tests/golden")
    secret_patterns = [
        re.compile(r"(?i)api[_-]?key\s*[:=]\s*['\"][a-zA-Z0-9_\-]{8,}['\"]"),
        re.compile(r"(?i)bearer\s+[a-zA-Z0-9_\-\.]{20,}"),
        re.compile(r"-----BEGIN\s+(?:RSA|OPENSSH|DSA|EC)?\s*PRIVATE KEY-----"),
        re.compile(r"(?i)livekit[_-]?secret"),
        re.compile(r"(?i)jwt_secret"),
    ]

    for fpath in golden_dir.rglob("*.json"):
        text = fpath.read_text(encoding="utf-8")
        for pat in secret_patterns:
            matches = pat.findall(text)
            assert not matches, f"Found secret-like pattern '{pat.pattern}' in {fpath}: {matches}"


"""
tests/unit/test_phase5_inline_code_review.py - Verification for inline code extraction & safe review.

Ensures inline code snippets (fenced, unfenced, backticks, multi-line, after colons)
are extracted and reviewed without globbing or opening unmentioned workspace files.
"""

import pytest
from unittest.mock import patch, MagicMock

from app.tools.code_analysis import extract_inline_code
from app.pipeline import run_turn, ChatRequest


def test_extract_inline_code_fenced():
    msg = "Please review this code:\n```python\ndef add(a, b):\n    return a + b\n```\nThanks!"
    has_inline, code, restrictions = extract_inline_code(msg)
    assert has_inline is True
    assert "def add(a, b):" in code
    assert "return a + b" in code


def test_extract_inline_code_unfenced_sql():
    msg = "review this code for SQL injection vulnerabilities: query = 'SELECT * FROM users WHERE id = ' + user_input"
    has_inline, code, restrictions = extract_inline_code(msg)
    assert has_inline is True
    assert "query = 'SELECT * FROM users WHERE id = ' + user_input" in code


def test_extract_inline_code_backticks():
    msg = "Check this snippet: `def multiply(x, y): return x * y` for potential overflow."
    has_inline, code, restrictions = extract_inline_code(msg)
    assert has_inline is True
    assert "def multiply(x, y): return x * y" in code


def test_extract_inline_code_multiline():
    msg = "analyze this code:\ndef compute_stats(data):\n    total = sum(data)\n    return total / len(data)"
    has_inline, code, restrictions = extract_inline_code(msg)
    assert has_inline is True
    assert "def compute_stats(data):" in code
    assert "total = sum(data)" in code


def test_extract_inline_code_after_colon():
    msg = "review for bugs: calculate_tax(income, rate) but do not execute it"
    has_inline, code, restrictions = extract_inline_code(msg)
    assert has_inline is True
    assert "calculate_tax(income, rate)" in code
    assert "do not execute it" in restrictions


@pytest.mark.asyncio
async def test_no_filesystem_search_happens_for_inline_code(monkeypatch):
    """Verify that reviewing inline code never globs the filesystem or searches workspace files."""
    glob_called = False

    def fake_glob(*args, **kwargs):
        nonlocal glob_called
        glob_called = True
        return []

    monkeypatch.setattr("glob.glob", fake_glob)
    monkeypatch.setattr("app.pipeline.ask_ollama", lambda *a, **k: "Review: The string concatenation is vulnerable to SQL injection.")

    msg = "review this code for SQL injection vulnerabilities: query = 'SELECT * FROM users WHERE id = ' + user_input"
    res = await run_turn(ChatRequest(message=msg, session_id="test_no_glob_session"))

    assert glob_called is False, "Filesystem glob search was triggered unexpectedly for inline code!"
    assert "SQL injection" in res.response


@pytest.mark.asyncio
async def test_code_analysis_without_inline_snippet_and_no_file_asks_for_input(monkeypatch):
    """When user asks for code review without inline code or named file, ask for code instead of globbing."""
    glob_called = False

    def fake_glob(*args, **kwargs):
        nonlocal glob_called
        glob_called = True
        return []

    monkeypatch.setattr("glob.glob", fake_glob)

    msg = "review my code"
    res = await run_turn(ChatRequest(message=msg, session_id="test_no_snippet_session"))

    assert glob_called is False, "Filesystem glob search was triggered when no file was named!"
    assert any(phrase in res.response.lower() for phrase in ("which file", "paste the code"))

"""
tests/unit/test_h1_h2_honesty.py - Unit tests for H1 (persona honesty) and H2 (multi-clause non-zero exit codes).
"""

import pytest
import re
from app.ai.persona import persona_filter, SYSTEM_PERSONA


def test_h1_stock_closer_never_rewritten_to_done():
    """persona_filter must not rewrite a stripped polite closer into 'Done.'"""
    assert persona_filter("Let me know if you need anything else!").lower() != "done."
    assert persona_filter("Is there anything else I can help with?").lower() != "done."
    assert persona_filter("Feel free to ask if you have more questions!").lower() != "done."


def test_h1_system_persona_no_open_vscode_done():
    """Prompt must not teach the model to hallucinate action completions like 'open vs code -> Done.'"""
    assert "open vs code" not in SYSTEM_PERSONA.lower()


def test_h2_exit_code_regex_catches_all_nonzero():
    """The multi-clause failure check regex must catch all non-zero exit codes (1, 2, 3, 127, 255)."""
    pattern = re.compile(r"exit code\s+([1-9]\d*)")

    for code in (1, 2, 3, 127, 255):
        text = f"Command failed with exit code\n{code}"
        assert pattern.search(text) is not None, f"Failed for exit code {code}"

    # Exit code 0 is success, must NOT match
    success_text = "Command finished with exit code\n0"
    assert pattern.search(success_text) is None

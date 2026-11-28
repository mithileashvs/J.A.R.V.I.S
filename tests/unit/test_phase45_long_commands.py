"""
tests/unit/test_phase45_long_commands.py - Unit tests for Phase 4.5 long commands and dangling ending detection.

Verifies:
1. looks_incomplete detects trailing dangling words:
   and, then, but, or, because, if, with, at, to, for, named, called, message, name, time.
2. looks_incomplete detects trailing phrase: "and if they fail".
3. The 3 sample multi-clause commands evaluate to NOT incomplete when fully spoken:
   - "Open VS Code, then run pytest on the voice tests only, and if anything fails explain the first error."
   - "Create a task to review the pull request, remind me at five p.m., and open the project folder."
   - "First check git status, second run the unit tests, third if they pass commit with message fix auth, finally don't push."
4. Truncated commands cut at natural pauses (e.g. after 'commit with message', 'remind me at', 'voice tests only and') evaluate to incomplete and are NOT executed as terminal actions.
"""

import pytest
from app.voice.voice_vocabulary import looks_incomplete, TERMINAL_CONNECTORS, TRAILING_PHRASES


def test_dangling_ending_words_in_terminal_connectors():
    """All required dangling ending words must be recognized by looks_incomplete."""
    required_words = [
        "and", "then", "but", "or", "because", "if", "with", "at", "to",
        "for", "named", "called", "message", "name", "time"
    ]
    for word in required_words:
        assert word in TERMINAL_CONNECTORS, f"Missing '{word}' in TERMINAL_CONNECTORS"
        assert looks_incomplete(f"please run the tool {word}"), f"Failed to detect trailing dangling '{word}'"


def test_dangling_ending_phrases():
    """Trailing 'and if they fail' must be recognized as incomplete."""
    assert looks_incomplete("run unit tests and if they fail") is True
    assert looks_incomplete("Open VS Code, then run pytest on the voice tests only, and if they fail") is True


def test_three_sample_commands_complete():
    """Full 3 sample commands must NOT be flagged as incomplete."""
    cmd1 = "Open VS Code, then run pytest on the voice tests only, and if anything fails explain the first error."
    cmd2 = "Create a task to review the pull request, remind me at five p.m., and open the project folder."
    cmd3 = "First check git status, second run the unit tests, third if they pass commit with message fix auth, finally don't push."

    assert looks_incomplete(cmd1) is False
    assert looks_incomplete(cmd2) is False
    assert looks_incomplete(cmd3) is False


def test_sample_commands_cut_at_natural_pause():
    """Commands cut at natural pauses must be flagged as incomplete."""
    # Truncated after 'commit with message'
    pause_cmd3 = "First check git status, second run the unit tests, third if they pass commit with message"
    assert looks_incomplete(pause_cmd3) is True

    # Truncated after 'remind me at'
    pause_cmd2 = "Create a task to review the pull request, remind me at"
    assert looks_incomplete(pause_cmd2) is True

    # Truncated after 'voice tests only, and'
    pause_cmd1 = "Open VS Code, then run pytest on the voice tests only, and"
    assert looks_incomplete(pause_cmd1) is True


def test_voice_continuation_buffer_handles_natural_pauses():
    """A natural pause (0.5 - 1.2s) with dangling connector is retained in buffer and merged once completed."""
    from app.voice.voice_vocabulary import VoiceContinuationBuffer, merge_continuation

    buf = VoiceContinuationBuffer(window_seconds=15.0)
    # Speaker pauses after "commit with message"
    buf.store(
        session_id="test_sess",
        text="First check git status, third if they pass commit with message",
    )

    pending = buf.get_pending("test_sess")
    assert pending is not None
    assert pending.text.endswith("message")

    # Second chunk arrives after 0.8s pause: "fix auth, finally don't push"
    popped = buf.pop("test_sess")
    merged = merge_continuation(popped.text, "fix auth, finally don't push")
    assert merged == "First check git status, third if they pass commit with message fix auth, finally don't push"
    assert looks_incomplete(merged) is False

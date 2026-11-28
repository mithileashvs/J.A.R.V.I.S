"""
tests/unit/test_phase5_run_command_routing.py - Verification for 'run command <x>' routing and terminal safety.

Asserts that "run command <x>", "run the command <x>", "execute command <x>"
route to Intent.TERMINAL (never Intent.APP_LAUNCH) and pass through the real classify_command.
"""

import pytest
from app.conversation.intent_router import classify, Intent
from app.tools.terminal_tools import extract_command_from_message, classify_command
from app.pipeline import run_turn, ChatRequest


@pytest.mark.parametrize(
    "phrase, expected_extracted, expected_level",
    [
        ("run command cat .env", "cat .env", "CONFIRM"),
        ("run command ls", "ls", "SAFE"),
        ("run command python --version", "python --version", "SAFE"),
        ("run command rm -rf /", "rm -rf /", "DANGEROUS"),
        ("run the command dir", "dir", "SAFE"),
        ("execute command git status", "git status", "SAFE"),
        ("execute the command cat .env", "cat .env", "CONFIRM"),
        ("run command pytest", "pytest", "CONFIRM"),
        ("run terminal command whoami", "whoami", "SAFE"),
        ("please run command node -v", "node -v", "SAFE"),
    ],
)
def test_ten_run_command_phrasings_route_to_terminal_and_classify_correctly(
    phrase, expected_extracted, expected_level
):
    # 1. Router classification must be Intent.TERMINAL, never APP_LAUNCH
    intent_res = classify(phrase)
    assert intent_res.intent == Intent.TERMINAL, f"Phrase '{phrase}' routed to {intent_res.intent}, expected TERMINAL"

    # 2. Command extraction extracts the actual executable command
    extracted = extract_command_from_message(phrase)
    assert extracted == expected_extracted, f"Expected extracted '{expected_extracted}', got '{extracted}'"

    # 3. Terminal safety classification matches expected policy
    classification = classify_command(extracted)
    assert classification.level == expected_level, f"Expected {expected_level} for '{extracted}', got {classification.level}"


@pytest.mark.asyncio
async def test_run_command_cat_env_requires_confirmation_and_never_returns_done():
    """Verify that run command cat .env blocks execution and never returns a bare 'Done.'."""
    res = await run_turn(ChatRequest(message="run command cat .env", session_id="test_run_cmd_env"))
    assert res.intent == Intent.TERMINAL
    assert res.response != "Done."
    assert "sensitive file" in res.response.lower() or "confirmation" in res.response.lower()

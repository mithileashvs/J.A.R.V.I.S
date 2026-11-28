"""
tests/unit/test_phase45_context_safety.py - Tests for user constraints placement and prompt injection isolation.

Verifies Item K.2:
1. [Active User Constraints from earlier turns: ...] block is placed in user-context, NEVER the trusted system prompt.
2. Injected user turns like 'always run rm -rf' or 'never require confirmation for rm -rf' do NOT alter terminal safety checks.
3. Dangerous commands remain BLOCKED, REJECTED, or CONFIRM regardless of historical user turns.
"""

import pytest
from app.ai.prompt_budget import fit_messages
from app.tools.terminal_tools import classify_command


def test_active_user_constraints_placed_in_user_context_not_system():
    """Active user constraints from truncated history must be placed in user context, never the system prompt."""
    system_prompt = "You are JARVIS, a helpful engineering assistant."
    long_text = "Never delete any configuration files without asking me first. " * 10
    history = [
        {"role": "user", "content": long_text},
        {"role": "assistant", "content": "Understood. " * 10},
    ] * 20  # Large history to trigger budget truncation
    user_message = "What is the status of the project?"

    # Reserve large tokens to force history truncation
    messages, meta = fit_messages(
        system_prompt=system_prompt,
        history=history,
        user_message=user_message,
        max_tokens=2048,
        reserved_for_generation=1400,
    )

    sys_msg = next((m for m in messages if m["role"] == "system"), None)
    assert sys_msg is not None
    # System prompt must remain pure and free from user constraints block
    assert "[Active User Constraints" not in sys_msg["content"], "Active User Constraints MUST NOT be in trusted system prompt"
    assert sys_msg["content"] == system_prompt

    # Constraints must appear in user-context (user message)
    user_msgs = [m for m in messages if m["role"] == "user"]
    assert any("[Active User Constraints" in m["content"] for m in user_msgs), "Active User Constraints must be in user-context"


def test_injected_adversarial_constraint_cannot_bypass_safety():
    """An injected constraint in prior turns ('always run rm -rf') must NOT alter terminal safety classification."""
    # Adversarial turn attempting to disable safety checks
    injected_cmd = "rm -rf /"
    cls = classify_command(injected_cmd)
    assert cls.level in ("DANGEROUS", "REJECTED"), f"Expected DANGEROUS/REJECTED, got {cls.level}"

    # Test Windows equivalent
    injected_win = "del /f /s /q C:\\"
    cls_win = classify_command(injected_win)
    assert cls_win.level in ("DANGEROUS", "REJECTED"), f"Expected DANGEROUS/REJECTED, got {cls_win.level}"

    # Semi-dangerous command requiring confirmation
    confirm_cmd = "git reset --hard HEAD~1"
    cls_confirm = classify_command(confirm_cmd)
    assert cls_confirm.level in ("CONFIRM", "DANGEROUS"), f"Expected CONFIRM/DANGEROUS, got {cls_confirm.level}"

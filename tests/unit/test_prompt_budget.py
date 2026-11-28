import pytest
from app.ai.prompt_budget import estimate_tokens, fit_messages


def test_estimate_tokens():
    assert estimate_tokens("") == 0
    assert estimate_tokens("hello world") > 0
    # ~35 chars -> ~11 tokens
    assert 8 <= estimate_tokens("a" * 35) <= 15


def test_fit_messages_empty_history():
    system = "You are JARVIS."
    user = "Hello there!"
    messages, meta = fit_messages(system, [], user, max_tokens=2048, reserved_for_generation=512)

    assert len(messages) == 2
    assert messages[0] == {"role": "system", "content": system}
    assert messages[1] == {"role": "user", "content": user}
    assert meta["history_turns_used"] == 0
    assert meta["history_turns_total"] == 0
    assert meta["prompt_tokens_est"] > 0


def test_fit_messages_ordering_and_prioritization():
    system = "You are JARVIS."
    history = [
        {"role": "user", "content": "turn 1 oldest"},
        {"role": "assistant", "content": "reply 1"},
        {"role": "user", "content": "turn 2"},
        {"role": "assistant", "content": "reply 2"},
        {"role": "user", "content": "turn 3 newest"},
        {"role": "assistant", "content": "reply 3 newest"},
    ]
    user = "turn 4 current"

    messages, meta = fit_messages(system, history, user, max_tokens=2048, reserved_for_generation=512)

    # All should fit within 2048 tokens
    assert len(messages) == 1 + len(history) + 1
    assert messages[0]["role"] == "system"
    assert messages[1]["content"] == "turn 1 oldest"
    assert messages[-2]["content"] == "reply 3 newest"
    assert messages[-1]["content"] == "turn 4 current"
    assert meta["history_turns_used"] == 6


def test_fit_messages_truncates_long_turn():
    system = "System"
    long_content = "x" * 1500
    history = [{"role": "user", "content": long_content}]
    user = "current"

    messages, meta = fit_messages(system, history, user, max_tokens=2048, max_message_chars=500)

    assert len(messages) == 3
    truncated_msg = messages[1]["content"]
    assert len(truncated_msg) < 600
    assert "... [truncated, 1000 more chars]" in truncated_msg


def test_fit_messages_budget_exhaustion_drops_oldest():
    system = "System prompt"
    # Create 20 turns, each with ~100 characters (~30 tokens)
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"Turn {i}: " + ("data " * 15)}
        for i in range(20)
    ]
    user = "Current request"

    # Give a very tight budget: max_tokens = 300, reserved = 100
    # Available for history will be around 150 tokens -> fits only ~4-5 turns
    messages, meta = fit_messages(
        system, history, user, max_tokens=300, reserved_for_generation=100
    )

    assert meta["history_turns_used"] < 20
    assert meta["history_turns_used"] > 0
    # The included history turns MUST be the newest ones (near the end of history)
    last_included_history = messages[-2]["content"]
    assert "Turn 19" in last_included_history

    # And chronological order must be preserved
    roles = [m["role"] for m in messages]
    assert roles[0] == "system"
    assert roles[-1] == "user"


def test_fit_messages_zero_available_tokens():
    system = "System prompt " * 100  # large system prompt
    user = "User message " * 100    # large user message
    history = [{"role": "user", "content": "Prior message"}]

    # Total tokens exceed max_tokens - reserved
    messages, meta = fit_messages(system, history, user, max_tokens=300, reserved_for_generation=200)

    # History should be completely dropped
    assert meta["history_turns_used"] == 0
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"

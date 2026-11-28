"""
Phase 2 Permanent Regression Tests: Conversation History & Context Preservation.
Verifies history ordering, 20-turn context window, active constraint survival
across token-budget truncation, and session isolation.
"""

import pytest
import uuid
from app.ai.prompt_budget import fit_messages
from app.memory.memory import save_message, get_history


def test_history_constraint_preservation_across_truncation():
    system = "You are JARVIS."
    history = [
        {"role": "user", "content": "Always keep responses under 2 sentences. Strictly do not modify any files."},
        {"role": "assistant", "content": "Understood. I will keep responses under 2 sentences and never modify files."},
    ]
    # Pad history with many turns to force token-budget truncation of older turns
    for i in range(15):
        history.append({"role": "user", "content": f"Query {i}: tell me more about component {i} in detail."})
        history.append({"role": "assistant", "content": f"Response {i}: component {i} details here."})

    user = "What is component 15?"

    # Small max_tokens forces truncation of the earliest turns containing the constraints
    messages, meta = fit_messages(system, history, user, max_tokens=400, reserved_for_generation=100)

    # Verify history was indeed truncated
    assert meta["history_turns_used"] < meta["history_turns_total"]
    assert len(meta["preserved_constraints"]) > 0

    # Verify that the active restrictions from the dropped turns were preserved in user context, NEVER trusted system prompt
    sys_content = messages[0]["content"]
    assert "[Active User Constraints" not in sys_content, "Active User Constraints MUST NOT be in trusted system prompt"
    assert sys_content == system

    user_content = messages[-1]["content"]
    assert "[Active User Constraints from earlier turns:" in user_content
    assert any("sentences" in c for c in meta["preserved_constraints"])
    assert "sentences" in user_content or "modify any files" in user_content
    assert user in user_content

    # Chronological ordering preserved
    assert messages[0]["role"] == "system"
    assert messages[-1]["role"] == "user"


def test_history_chronological_ordering():
    system = "System"
    history = [
        {"role": "user", "content": "Turn 1"},
        {"role": "assistant", "content": "Reply 1"},
        {"role": "user", "content": "Turn 2"},
        {"role": "assistant", "content": "Reply 2"},
    ]
    user = "Turn 3"
    messages, meta = fit_messages(system, history, user, max_tokens=1000)

    contents = [m["content"] for m in messages]
    assert contents == ["System", "Turn 1", "Reply 1", "Turn 2", "Reply 2", "Turn 3"]


def test_session_history_isolation():
    session_a = f"test-hist-a-{uuid.uuid4().hex[:6]}"
    session_b = f"test-hist-b-{uuid.uuid4().hex[:6]}"

    save_message(session_a, "user", "Session A unique message 12345")
    save_message(session_b, "user", "Session B unique message 67890")

    hist_a = get_history(session_a, limit=20)
    hist_b = get_history(session_b, limit=20)

    contents_a = [m["content"] for m in hist_a]
    contents_b = [m["content"] for m in hist_b]

    assert "Session A unique message 12345" in contents_a
    assert "Session B unique message 67890" not in contents_a

    assert "Session B unique message 67890" in contents_b
    assert "Session A unique message 12345" not in contents_b


def test_context_window_size():
    # Verify get_history supports fetching 20 turns
    session_id = f"test-hist-size-{uuid.uuid4().hex[:6]}"
    for i in range(25):
        save_message(session_id, "user", f"Message {i}")

    hist_20 = get_history(session_id, limit=20)
    assert len(hist_20) == 20
    assert hist_20[-1]["content"] == "Message 24"

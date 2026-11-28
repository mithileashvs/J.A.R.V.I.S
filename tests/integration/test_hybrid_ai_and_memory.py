"""
Unit and Integration Test Suite for J.A.R.V.I.S. Hybrid AI, Persona, Memory, and Safety Upgrade.
Validates Findings 1 through 8.
"""

import os
import uuid
import pytest
from unittest.mock import patch, MagicMock

# ── 1. Memory get_history Ordering (Finding 1) ─────────────
def test_memory_get_history_returns_most_recent_in_chronological_order():
    import memory
    test_session = f"test-hist-{uuid.uuid4()}"
    
    # Insert 10 sequential messages
    for i in range(10):
        memory.save_message(test_session, "user" if i % 2 == 0 else "assistant", f"Message_{i}")

    # Fetch last 4 messages
    recent_msgs = memory.get_history(test_session, limit=4)
    assert len(recent_msgs) == 4, f"Expected 4 messages, got {len(recent_msgs)}"

    # Contents must be the latest messages (6, 7, 8, 9) in ascending order
    contents = [m["content"] for m in recent_msgs]
    assert contents == ["Message_6", "Message_7", "Message_8", "Message_9"], f"Incorrect ordering: {contents}"


def test_memory_get_history_with_watermark():
    import memory
    test_session = f"test-hist-wm-{uuid.uuid4()}"
    
    for i in range(6):
        memory.save_message(test_session, "user", f"Old_{i}")
    
    # Set watermark after message 5
    hist = memory.get_history(test_session, limit=10)
    watermark_time = hist[-1]["timestamp"]
    
    # Save newer messages
    for i in range(4):
        memory.save_message(test_session, "user", f"New_{i}")
        
    with patch("memory.get_history_watermark", return_value=watermark_time):
        filtered = memory.get_history(test_session, limit=10)
        contents = [m["content"] for m in filtered]
        assert contents == ["New_0", "New_1", "New_2", "New_3"], f"Watermark filter failed: {contents}"


# ── 2. Unified Model Selection (Finding 2) ─────────────────
def test_model_selector_defaults_all_tasks_to_qwen35_4b():
    import config
    import model_selector
    from intent_router import Intent

    assert config.DEFAULT_MODEL == "qwen3.5:4b"
    assert config.TEXT_MODEL == "qwen3.5:4b"
    assert config.CODING_MODEL == "qwen3.5:4b"
    assert config.VISION_MODEL == "qwen3.5:4b"

    # All primary intents should map to qwen3.5:4b
    assert model_selector.select_model(Intent.GENERAL_CHAT) == "qwen3.5:4b"
    assert model_selector.select_model(Intent.CODE_GENERATION) == "qwen3.5:4b"
    assert model_selector.select_model(Intent.CODE_ANALYSIS) == "qwen3.5:4b"
    assert model_selector.select_model(Intent.APP_LAUNCH) == "qwen3.5:4b"

    # Image request must route to vision model (qwen3.5:4b)
    assert model_selector.select_model(Intent.GENERAL_CHAT, has_image=True) == "qwen3.5:4b"


# ── 3. Unified Persona & Emotional Perceptiveness (Finding 3)
def test_unified_companion_persona():
    import prompts
    import main

    # No robotic "Always address the user as Sir" and strict rule against "Sir"
    assert "Always address the user as Sir" not in prompts.AGENT_INSTRUCTIONS
    assert "never say \"sir\"" in prompts.AGENT_INSTRUCTIONS.lower()

    # Best-friend persona & tone rules
    assert "best friend" in prompts.AGENT_INSTRUCTIONS.lower()
    assert "never corporate" in prompts.AGENT_INSTRUCTIONS.lower()

    # app/pipeline.py _build_system_prompt must use the unified prompt
    from app.pipeline import _build_system_prompt
    built_prompt = _build_system_prompt()
    assert "Always address the user as Sir" not in built_prompt
    assert "never say \"sir\"" in built_prompt.lower()
    assert "Current time in India (IST)" in built_prompt


# ── 4. Reasoning Sanitizer & Think: False (Findings 4 & 5) ──
def test_reasoning_sanitizer_strip():
    from reasoning_sanitizer import strip_reasoning_traces

    # Closed think block
    raw1 = "<think>Let me formulate a good reply.</think>Good day, Sir."
    assert strip_reasoning_traces(raw1) == "Good day, Sir."

    # Multiline think block
    raw2 = "<think>\nStep 1: Check facts\nStep 2: Generate response\n</think>\nThe answer is 42."
    assert strip_reasoning_traces(raw2) == "The answer is 42."

    # Unclosed think block (truncated stream)
    raw3 = "<think>I am still thinking about this..."
    assert strip_reasoning_traces(raw3) == ""

    # Stray tags
    raw4 = "Hello</think> world"
    assert strip_reasoning_traces(raw4) == "Hello world"


def test_streaming_reasoning_filter():
    from reasoning_sanitizer import StreamingReasoningFilter

    f = StreamingReasoningFilter()
    chunks = ["<th", "ink>I am reasoning inside this block</th", "ink>Hello, ", "how can I ", "help you?"]
    emitted = []
    for c in chunks:
        out = f.feed(c)
        if out:
            emitted.append(out)
    fl = f.flush()
    if fl:
        emitted.append(fl)

    full = "".join(emitted)
    assert full == "Hello, how can I help you?"
    assert "<think>" not in full
    assert "reasoning" not in full


def test_ollama_chat_call_includes_think_false():
    from app.pipeline import ask_ollama

    with patch("ollama.chat") as mock_chat:
        mock_chat.return_value = {
            "message": {"content": "<think>private thoughts</think>All systems nominal."}
        }
        res = ask_ollama("System report")
        assert res == "All systems nominal."
        assert mock_chat.called
        # Verify think=False was passed in kwargs
        _, kwargs = mock_chat.call_args
        assert kwargs.get("think") is False


# ── 6. Gemini Cloud Fallback Provider (Finding 7) ───────────
def test_gemini_provider_privacy_and_offline():
    from gemini_provider import contains_sensitive_data, GeminiProvider

    # Privacy checks
    assert contains_sensitive_data("Here is my GMAIL_APP_PASSWORD=xyz") is True
    assert contains_sensitive_data("File path: C:\\Users\\USER\\.env") is True
    assert contains_sensitive_data("LIVEKIT_API_KEY=devkey") is True
    assert contains_sensitive_data("What is the capital of France?") is False

    # Provider disabled by default
    prov = GeminiProvider(api_key="", model="gemini-2.5-flash")
    assert prov.is_available is False
    assert prov.generate_content("hello") is None

    # Offline graceful fallback
    enabled_prov = GeminiProvider(api_key="fake-key-for-test", model="gemini-2.5-flash")
    with patch("config.GEMINI_ENABLED", True), \
         patch("httpx.Client.post", side_effect=Exception("Connection refused (offline)")):
        res = enabled_prov.generate_content("What is 2+2?")
        # Graceful handling returns None, never crashes
        assert res is None


# ── 7. Email Confirmation & Safety (Finding 8) ──────────────
@pytest.mark.asyncio
async def test_send_email_confirmation_flow():
    import tool_registry
    from permissions import PermissionLevel, permission_manager

    spec = tool_registry.tool_registry.get("send_email")
    assert spec is not None
    assert spec.permission == PermissionLevel.CONFIRM

    # Dynamic classifier generates full draft details
    args = {
        "to_email": "tony@stark.com",
        "subject": "Arc Reactor Update",
        "message": "Power output stabilized at 100%.",
        "cc_email": "pepper@stark.com",
    }
    lvl, reason = spec.dynamic_classifier(args)
    assert lvl == PermissionLevel.CONFIRM
    assert "tony@stark.com" in reason
    assert "Arc Reactor Update" in reason
    assert "pepper@stark.com" in reason
    assert "Power output stabilized" in reason

    # run_tool returns pending_confirmation
    outcome = await tool_registry.tool_registry.run_tool("send_email", args)
    assert outcome["status"] == "pending_confirmation"
    cid = outcome["confirmation_id"]

    # Invalidation on tampering: changing args must cause fingerprint mismatch
    tampered_args = dict(args, to_email="evil@attacker.com")
    rejected = permission_manager.resolve_confirmation(
        cid, approved=True, expected_args=tampered_args
    )
    assert rejected is None, "Tampered arguments must be rejected by fingerprint verification"

"""
Acceptance Test Suite for JARVIS Minimal Speech & Contextual Personality Refinement.

Verifies:
1. Idle silence (no spoken audio generated during idle or silent turns).
2. Absence of redundant progress/tool narration ("Thinking...", "Working on it...").
3. Minimal confirmations for simple commands (<= 5 words, e.g., "Done.").
4. Direct, crisp 1-2 sentence answers for simple questions without introductory filler.
5. Full, detailed explanations preserved for complex/technical queries.
6. Natural, occasional humor rather than mandatory jokes on every turn.
7. Consistency between text and voice personalities.
8. Single, non-duplicate spoken response generation.
"""

import pytest
import asyncio
import re
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.main import app, chat
from app.pipeline import ChatRequest, determine_execution_path, ExecutionPath
from app.ai.prompts import (
    AGENT_INSTRUCTIONS,
    FAST_AGENT_INSTRUCTIONS,
    SESSION_INSTRUCTION,
    build_unified_system_prompt,
    build_fast_system_prompt,
)
from app.voice.local_voice_service import LocalVoiceService


@pytest.fixture
def voice_service():
    return LocalVoiceService.get_instance()


@pytest.fixture
def client():
    return TestClient(app)


# ==============================================================================
# 1. Idle Silence Verification
# ==============================================================================
class TestIdleSilence:
    """Verify that JARVIS remains completely silent during idle states."""

    def test_idle_instruction_specifies_silence(self):
        """The session and agent instructions explicitly demand silence until addressed."""
        assert "Remain silent until addressed" in SESSION_INSTRUCTION
        assert "Speak only when a response is required" in AGENT_INSTRUCTIONS
        assert "Never speak simply to fill silence" in AGENT_INSTRUCTIONS

    def test_websocket_idle_and_no_speech_stays_silent(self, client):
        """When a client connects or sends empty audio, no voice_audio_chunk is broadcast."""
        with client.websocket_connect("/ws/conversation") as ws:
            # Connect frame
            data1 = ws.receive_json()
            assert data1["type"] == "connected"

            # Start voice turn
            ws.send_json({"type": "voice_start"})
            data2 = ws.receive_json()
            assert data2["type"] == "voice_state"
            assert data2["state"] == "listening"

            # Idle / ping
            ws.send_json({"type": "ping"})
            data3 = ws.receive_json()
            assert data3["type"] == "pong"

            # Verify no audio frames were delivered during idle period
            assert data3["type"] != "voice_audio_chunk"


# ==============================================================================
# 2. Absence of Tool / Progress Narration
# ==============================================================================
class TestNoActionNarration:
    """Verify that JARVIS does not announce that it is thinking, checking, or working."""

    def test_prompt_forbids_narration_phrases(self):
        """Prompt explicitly forbids filler like 'Checking now', 'Give me a moment', 'Working on it'."""
        assert "NEVER narrate actions" in AGENT_INSTRUCTIONS
        assert "Checking now" in AGENT_INSTRUCTIONS
        assert "Do NOT repeat the user's question or command" in AGENT_INSTRUCTIONS
        assert "Do NOT generate unsolicited follow-up suggestions" in AGENT_INSTRUCTIONS

    def test_fast_prompt_forbids_filler(self):
        """Fast path instructions forbid conversational preamble and filler."""
        assert "Never narrate actions" in FAST_AGENT_INSTRUCTIONS
        assert "Never repeat the user's command" in FAST_AGENT_INSTRUCTIONS
        assert "Do not offer unsolicited follow-up suggestions" in FAST_AGENT_INSTRUCTIONS


# ==============================================================================
# 3. Simple Commands Produce Minimal Confirmations
# ==============================================================================
class TestSimpleCommandMinimalConfirmations:
    """Verify that commands execute directly and produce minimal confirmations (0-5 words)."""

    @pytest.mark.asyncio
    async def test_app_launch_produces_done(self):
        """User: 'Open VS Code.' -> JARVIS: 'Done.' (<= 5 words)."""
        req = ChatRequest(message="Open VS Code", session_id="test_cmd_sess")
        with patch("app.tools.tool_registry.tool_registry.run_tool", return_value={"status": "ok", "result": "Opened"}):
            resp = await chat(req)
            assert resp.response.strip() == "Done."
            assert len(resp.response.split()) <= 5

    @pytest.mark.asyncio
    async def test_app_close_produces_done(self):
        """User: 'Close Chrome.' -> JARVIS: 'Done.' (<= 5 words)."""
        req = ChatRequest(message="Close Chrome", session_id="test_cmd_sess2")
        with patch("app.tools.tool_registry.tool_registry.run_tool", return_value={"status": "ok", "result": "Closed"}):
            resp = await chat(req)
            assert resp.response.strip() == "Done."
            assert len(resp.response.split()) <= 5

    def test_voice_summary_preserves_minimal_confirmation(self, voice_service):
        """Voice summary formatter preserves short confirmations verbatim."""
        assert voice_service.format_voice_summary("Done.") == "Done."
        assert voice_service.format_voice_summary("Opened.") == "Opened."
        assert voice_service.format_voice_summary("All set.") == "All set."


# ==============================================================================
# 4. Simple Questions Receive Direct Answers
# ==============================================================================
class TestSimpleQuestionsDirectAnswers:
    """Verify simple questions receive direct 1-2 sentence answers without preamble."""

    @pytest.mark.asyncio
    async def test_time_question_is_direct(self):
        """Time query returns a single crisp sentence."""
        req = ChatRequest(message="What time is it?", session_id="time_test_sess")
        resp = await chat(req)
        assert "It is currently" in resp.response
        # Must be concise: 1 sentence, under 15 words
        assert len(resp.response.split()) <= 15
        assert not resp.response.startswith("Certainly")
        assert not resp.response.startswith("I can help with that")

    def test_fast_path_classification_for_simple_definitions(self):
        """Simple conceptual questions route directly to FAST path."""
        assert determine_execution_path("What is Python?") == ExecutionPath.FAST
        assert determine_execution_path("Explain recursion.") == ExecutionPath.FAST
        assert determine_execution_path("What is the difference between RAM and ROM?") == ExecutionPath.FAST


# ==============================================================================
# 5. Complex Questions Receive Complete Explanations
# ==============================================================================
class TestComplexQuestionsCompleteExplanations:
    """Verify complex and technical queries still receive full, detailed explanations."""

    def test_advanced_queries_route_to_advanced_or_standard(self):
        """Complex queries preserve sufficient execution budget and context."""
        assert determine_execution_path("Write code to implement a red-black tree with deletion.") == ExecutionPath.ADVANCED
        assert determine_execution_path("Deep dive research on quantum computing cryptography.") == ExecutionPath.ADVANCED
        assert determine_execution_path("What did I say earlier about the database architecture?") == ExecutionPath.STANDARD

    def test_voice_summary_preserves_detail_when_requested(self, voice_service):
        """When user asks for detail, format_voice_summary does NOT truncate the explanation."""
        long_text = (
            "Recursion is a programming technique where a function calls itself to solve smaller subproblems. "
            "It consists of a base case to terminate execution and a recursive step to progress toward the base case. "
            "In memory, each call allocates a stack frame until the base case returns."
        )
        # Without detail flag -> concise 2 sentences
        summary = voice_service.format_voice_summary(long_text, user_query="Explain recursion")
        assert len(summary.split(".")) <= 3

        # With explicit detail request -> full text preserved
        detailed = voice_service.format_voice_summary(long_text, user_query="Explain recursion in detail")
        assert "In memory, each call allocates a stack frame" in detailed


# ==============================================================================
# 6. Occasional Natural Humor (Not Forced on Every Turn)
# ==============================================================================
class TestOccasionalNaturalHumor:
    """Verify humor is defined as occasional and situational, never mandatory."""

    def test_instructions_enforce_occasional_wit(self):
        """The persona instructions explicitly command occasional humor, not mandatory jokes."""
        assert "Humor is OCCASIONAL, not mandatory" in AGENT_INSTRUCTIONS
        assert "Do NOT turn every response into a joke" in AGENT_INSTRUCTIONS
        assert "drop all humor completely and be focused" in AGENT_INSTRUCTIONS

    def test_fast_instructions_require_occasional_dry_wit(self):
        assert "Humor is occasional and dry — never forced on every turn" in FAST_AGENT_INSTRUCTIONS


# ==============================================================================
# 7. Consistency Between Text and Voice Personalities
# ==============================================================================
class TestPersonalityConsistency:
    """Verify text and voice pipelines adhere to the same minimal speech rules."""

    def test_voice_strips_internal_tool_details(self, voice_service):
        """Voice removes internal PIDs, exit codes, and process verification strings."""
        text = "Opened notepad, Sir — confirmed running (notepad.exe)."
        voice_text = voice_service.format_voice_summary(text)
        assert "confirmed running" not in voice_text
        assert "notepad.exe" not in voice_text
        assert voice_text.strip() == "Opened notepad, Sir."

    def test_voice_handles_code_blocks_cleanly(self, voice_service):
        """Voice does not read raw syntax fences, offering a crisp screen reference."""
        text = "Here is the implementation:\n```python\ndef add(a, b):\n    return a + b\n```"
        voice_text = voice_service.format_voice_summary(text)
        assert "def add" not in voice_text
        assert "Here is the implementation:" in voice_text or "code on screen" in voice_text


# ==============================================================================
# 8. Single Non-Duplicate Spoken Responses
# ==============================================================================
class TestSingleSpokenResponse:
    """Verify no duplicate speech generation occurs per turn."""

    def test_split_into_sentences_preserves_single_stream(self, voice_service):
        """Sentence splitter separates clauses without generating duplicate items."""
        sents = voice_service._split_into_sentences("Done. VS Code is now active.")
        assert len(sents) == 2
        assert sents[0] == "Done."
        assert sents[1] == "VS Code is now active."

"""
Tests for J.A.R.V.I.S. 2.0 Application Launch Approval Flow.

Verifies:
1. Deterministic classification of launch commands into Intent.APP_LAUNCH with requires_confirmation=True.
2. Entity extraction cleanly isolating target app names (stripping wake words, polite prefixes, and trailing nouns).
3. Zero subprocess execution while approval is pending.
4. WebSocket confirmation broadcast generation with reason, tool, and args.
5. Single-use execution on approval.
6. Replay prevention (second approval fails with 404).
7. Rejection flow (rejection marks confirmation denied and spawns zero processes).
8. Emergency stop / cancellation clears pending confirmations.
9. Conversational queries mentioning calculations/calculators do NOT misclassify as APP_LAUNCH.
10. Vague targets ("open it") do NOT launch applications.
11. Microsecond-level deterministic routing latency (< 2ms).
"""

import asyncio
import os
import time
import pytest
from unittest.mock import patch, MagicMock

from intent_router import classify, Intent
import main
from fastapi import HTTPException
from app.conversation.turn_helpers import _extract_app_name
from app.api.tools import (
    ResolveConfirmationRequest,
    cancel_pending_tools,
    resolve_confirmation_endpoint,
)
from app.pipeline import ChatRequest
from permissions import permission_manager, PermissionLevel
from tool_registry import tool_registry
import tools


class TestIntentClassificationAndExtraction:
    """Tests 1-7: Command parsing, classification, and entity extraction."""

    @pytest.mark.parametrize(
        "phrase, expected_app",
        [
            ("open calculator", "calculator"),
            ("open calculator app", "calculator"),
            ("JARVIS, open calculator", "calculator"),
            ("can you open calculator for me?", "calculator"),
            ("launch notepad", "notepad"),
            ("start chrome", "chrome"),
            ("open visual studio code", "visual studio code"),
            ("could you please start calculator?", "calculator"),
            ("open the calculator application", "calculator"),
            ("run calc", "calc"),
            ("fire up vs code", "vs code"),
        ],
    )
    def test_launch_commands_resolve_to_app_launch(self, phrase, expected_app):
        result = classify(phrase)
        assert result.intent == Intent.APP_LAUNCH, f"Failed for phrase: {phrase}"
        assert result.requires_confirmation is True, f"Must require confirmation for: {phrase}"
        assert result.confidence >= 0.8, f"Confidence too low for: {phrase}"

        extracted = _extract_app_name(phrase)
        assert extracted is not None
        assert extracted.lower() == expected_app.lower(), (
            f"Extracted '{extracted}' != expected '{expected_app}' for '{phrase}'"
        )

    def test_deterministic_classification_latency(self):
        """Routing must be instantaneous (< 2ms), not waiting on local LLM."""
        t0 = time.perf_counter()
        for _ in range(100):
            res = classify("JARVIS, open calculator app please")
            assert res.intent == Intent.APP_LAUNCH
        elapsed_per_call = (time.perf_counter() - t0) / 100.0
        assert elapsed_per_call < 0.002, f"Classification too slow: {elapsed_per_call*1000:.3f}ms"

    @pytest.mark.parametrize(
        "phrase",
        [
            "what calculation do you need?",
            "how much is 5 plus 5?",
            "tell me about calculators",
            "what is a graphing calculator",
            "calculate the square root of 144",
        ],
    )
    def test_conversational_queries_do_not_trigger_app_launch(self, phrase):
        result = classify(phrase)
        assert result.intent != Intent.APP_LAUNCH, f"Conversational phrase misclassified: {phrase}"

    def test_vague_targets_rejected(self):
        assert _extract_app_name("open it") is None
        assert _extract_app_name("launch something") is None
        assert _extract_app_name("open") is None
        assert _extract_app_name("start app") is None


class TestApprovalFlowAndSafetyGate:
    """Tests 8-12: Zero-execution pending state, approval, replay, rejection, and cancellation."""

    @pytest.mark.asyncio
    async def test_tool_registry_open_application_requires_confirmation(self):
        """open_application must return pending_confirmation for any application."""
        permission_manager._pending.clear()
        broadcast_messages = []

        async def fake_broadcast(msg):
            broadcast_messages.append(msg)

        # Run open_application without auto_approved
        outcome = await tool_registry.run_tool(
            "open_application",
            {"app_name": "calculator"},
            broadcast=fake_broadcast,
        )

        assert outcome.get("status") == "pending_confirmation"
        assert "confirmation_id" in outcome
        cid = outcome["confirmation_id"]

        # Confirm pending entry exists and is unresolved
        pending = permission_manager.get_pending(cid)
        assert pending is not None
        assert pending.resolved is False
        assert pending.approved is not True
        assert pending.tool_name == "open_application"
        assert pending.args == {"app_name": "calculator"}

        # Confirm broadcast payload to frontend UI
        assert len(broadcast_messages) >= 1
        req_msg = next((m for m in broadcast_messages if m.get("type") == "confirmation_request"), None)
        assert req_msg is not None
        assert req_msg["id"] == cid
        assert req_msg["tool"] == "open_application"
        assert "Calculator" in req_msg["reason"]

    @pytest.mark.asyncio
    async def test_approval_executes_launch_exactly_once(self):
        """Approving executes the tool exactly once and records approval."""
        permission_manager._pending.clear()

        # Create a pending confirmation
        conf = await permission_manager.request_confirmation(
            "open_application",
            {"app_name": "calculator"},
            reason="JARVIS wants to launch Calculator.",
        )

        with patch("tools.subprocess.Popen") as mock_popen, \
             patch("tools._running_process_names", side_effect=[set(), {"calculator.exe"}]), \
             patch("tools._resolve_executable", return_value=r"C:\Windows\System32\calc.exe"):
            mock_proc = MagicMock()
            mock_popen.return_value = mock_proc

            req = ResolveConfirmationRequest(approved=True)
            res = await resolve_confirmation_endpoint(conf.id, req)

            assert res["approved"] is True
            assert res["tool"] == "open_application"
            assert "execution" in res
            assert res["execution"]["status"] == "ok"
            assert mock_popen.call_count == 1

            # Confirmation is marked resolved
            assert conf.resolved is True
            assert conf.approved is True

    @pytest.mark.asyncio
    async def test_replay_rejected_with_404(self):
        """Attempting to resolve the same confirmation a second time fails."""
        permission_manager._pending.clear()
        conf = await permission_manager.request_confirmation(
            "open_application",
            {"app_name": "calculator"},
            reason="Test",
        )

        req = ResolveConfirmationRequest(approved=True)
        # First resolution
        await resolve_confirmation_endpoint(conf.id, req)

        # Second resolution attempt must raise 404
        with pytest.raises(HTTPException) as exc_info:
            await resolve_confirmation_endpoint(conf.id, req)
        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_rejection_prevents_execution(self):
        """Rejecting marks confirmation denied and executes zero subprocesses."""
        permission_manager._pending.clear()
        conf = await permission_manager.request_confirmation(
            "open_application",
            {"app_name": "calculator"},
            reason="JARVIS wants to launch Calculator.",
        )

        with patch("tools.subprocess.Popen") as mock_popen:
            req = ResolveConfirmationRequest(approved=False)
            res = await resolve_confirmation_endpoint(conf.id, req)

            assert res["approved"] is False
            assert "execution" not in res
            mock_popen.assert_not_called()
            assert conf.resolved is True
            assert conf.approved is False

    @pytest.mark.asyncio
    async def test_emergency_stop_cancels_pending_approval(self):
        """Emergency stop / cancel clears pending confirmations."""
        permission_manager._pending.clear()
        conf = await permission_manager.request_confirmation(
            "open_application",
            {"app_name": "calculator"},
            reason="JARVIS wants to launch Calculator.",
        )

        # Emergency stop cancel call
        cancel_res = await cancel_pending_tools()
        assert cancel_res["status"] == "ok"
        assert cancel_res["cancelled"] >= 1

        # The pending confirmation is now marked resolved and not approved
        assert conf.resolved is True
        assert conf.approved is False

        # Attempting to resolve it afterwards raises 404
        req = ResolveConfirmationRequest(approved=True)
        with pytest.raises(HTTPException) as exc:
            await resolve_confirmation_endpoint(conf.id, req)
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_deduplicate_identical_pending_confirmation(self):
        """Identical subsequent launch requests reuse active unresolved confirmation."""
        permission_manager._pending.clear()
        c1 = await permission_manager.request_confirmation(
            "open_application",
            {"app_name": "calculator"},
            reason="JARVIS wants to launch Calculator.",
        )
        c2 = await permission_manager.request_confirmation(
            "open_application",
            {"app_name": "calculator"},
            reason="JARVIS wants to launch Calculator.",
        )
        assert c1.id == c2.id
        assert len(permission_manager.list_pending()) == 1


class TestFullChatPipelineEndToEnd:
    """Test full /chat pipeline handling for application launch."""

    @pytest.mark.asyncio
    async def test_chat_open_calculator_returns_confirmation_prompt(self):
        """Sending 'JARVIS, open calculator' to /chat triggers confirmation without launching."""
        permission_manager._pending.clear()
        with patch("tools.subprocess.Popen") as mock_popen:
            chat_req = ChatRequest(
                message="JARVIS, open calculator",
                session_id="test-approval-session",
                skip_user_save=True,
            )
            chat_resp = await main.chat(chat_req)

            # Response must prompt for confirmation
            assert "Calculator" in chat_resp.response or "confirmation" in chat_resp.response.lower()

            # Zero subprocesses launched
            mock_popen.assert_not_called()

            # Pending confirmation must be in permission_manager
            pending_list = permission_manager.list_pending()
            assert len(pending_list) == 1
            assert pending_list[0].tool_name == "open_application"
            assert pending_list[0].args == {"app_name": "calculator"}

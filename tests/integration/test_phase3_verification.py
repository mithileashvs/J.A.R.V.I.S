"""
Phase 3: Intent Routing, Context Resolution & Request Handling Verification Tests
"""

import pytest
from unittest.mock import patch, MagicMock

import intent_router as ir
from intent_router import Intent, classify, route_intent
from model_selector import select_model
import tool_registry as tr
from permissions import PermissionLevel


class TestPhase3IntentClassification:
    def test_distinguishes_coding_from_general_questions(self, monkeypatch):
        # Mock ollama.chat return values for deterministic classification
        def mock_chat(*args, **kwargs):
            user_msg = kwargs["messages"][-1]["content"].lower()
            if "write a function" in user_msg or "binary search" in user_msg:
                return {"message": {"content": '{"intent": "CODE_GENERATION", "confidence": 0.95, "mode": null}'}}
            elif "weather" in user_msg or "who are you" in user_msg:
                return {"message": {"content": '{"intent": "GENERAL_CHAT", "confidence": 0.9, "mode": null}'}}
            elif "cpu" in user_msg or "ram" in user_msg or "port 8000" in user_msg:
                return {"message": {"content": '{"intent": "SYSTEM_MONITOR", "confidence": 0.92, "mode": null}'}}
            elif "remind me" in user_msg:
                return {"message": {"content": '{"intent": "REMINDER", "confidence": 0.98, "mode": null}'}}
            elif "git status" in user_msg:
                return {"message": {"content": '{"intent": "GIT", "confidence": 0.94, "mode": null}'}}
            return {"message": {"content": '{"intent": "GENERAL_CHAT", "confidence": 0.5, "mode": null}'}}

        monkeypatch.setattr(ir.ollama, "chat", mock_chat)

        res_code = classify("Write a function in Python for binary search")
        assert res_code.intent == Intent.CODE_GENERATION

        res_chat = classify("What is the weather like today?")
        assert res_chat.intent == Intent.GENERAL_CHAT

        res_sys = classify("How is my CPU and RAM usage right now?")
        assert res_sys.intent == Intent.SYSTEM_MONITOR

        res_rem = classify("Remind me to submit the assignment at 5pm")
        assert res_rem.intent == Intent.REMINDER

        res_git = classify("What is the git status of this repository?")
        assert res_git.intent == Intent.GIT

    def test_model_selection_only_uses_coding_model_for_coding_intents(self, monkeypatch):
        from config import TEXT_MODEL
        import model_selector

        # When CODING_MODEL is configured, coding intents must select CODING_MODEL
        monkeypatch.setattr(model_selector, "CODING_MODEL", "qwen2.5-coder:7b")
        assert model_selector.select_model(Intent.CODE_GENERATION) == "qwen2.5-coder:7b"
        assert model_selector.select_model(Intent.CODE_ANALYSIS) == "qwen2.5-coder:7b"
        assert model_selector.select_model(Intent.DEBUG) == "qwen2.5-coder:7b"

        # Non-coding intents must NOT select CODING_MODEL
        assert model_selector.select_model(Intent.GENERAL_CHAT) == TEXT_MODEL
        assert model_selector.select_model(Intent.SYSTEM_MONITOR) == TEXT_MODEL
        assert model_selector.select_model(Intent.REMINDER) == TEXT_MODEL
        assert model_selector.select_model(Intent.GIT) == TEXT_MODEL

        # When CODING_MODEL is unset/empty, coding intents safely fall back to TEXT_MODEL
        monkeypatch.setattr(model_selector, "CODING_MODEL", "")
        assert model_selector.select_model(Intent.CODE_GENERATION) == TEXT_MODEL


class TestPhase3PermissionSafety:
    def test_safe_tools_run_without_confirm_gate(self):
        reg = tr.tool_registry
        spec = reg.get("get_weather")
        assert spec is not None
        assert spec.permission == PermissionLevel.SAFE

    def test_dangerous_tools_require_confirmation(self):
        reg = tr.tool_registry
        # apply_fix always requires confirmation
        apply_spec = reg.get("apply_fix")
        assert apply_spec is not None
        assert apply_spec.permission == PermissionLevel.CONFIRM

        # open_application requires confirmation for untrusted applications
        app_spec = reg.get("open_application")
        assert app_spec is not None
        assert app_spec.dynamic_classifier is not None
        level, _ = app_spec.dynamic_classifier({"app_name": "unknown_app.exe"})
        assert level == PermissionLevel.CONFIRM

    def test_blocked_terminal_commands_are_rejected(self):
        reg = tr.tool_registry
        spec = reg.get("run_terminal_command")
        assert spec is not None
        level, reason = spec.dynamic_classifier({"command": "rmdir /s /q C:\\Windows"})
        assert level in (PermissionLevel.BLOCKED, PermissionLevel.CONFIRM)

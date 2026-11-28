"""
Regression tests for status endpoint resilience, non-blocking health checks,
logging integrity, Intent.SCREEN_ANALYSIS context resolution, and Ollama startup logic.
"""

import os
import sys
import asyncio
import unittest
from unittest.mock import patch, MagicMock, AsyncMock

def _find_workspace():
    cur = os.path.dirname(os.path.abspath(__file__))
    while cur and cur != os.path.dirname(cur):
        if os.path.isfile(os.path.join(cur, "startup.bat")):
            return cur
        cur = os.path.dirname(cur)
    return os.path.dirname(os.path.abspath(__file__))

WORKSPACE_DIR = _find_workspace()
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from fastapi.testclient import TestClient
import main
from app.pipeline import _handle_phase3_intent
from intent_router import Intent


class TestStatusEndpointResilience(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def test_status_when_ollama_offline_returns_200_and_offline(self):
        """When Ollama is unavailable, /status must return HTTP 200 with ollama=offline and backend=online."""
        with patch("main.ollama.list", side_effect=ConnectionError("Failed to connect to Ollama")):
            resp = self.client.get("/status")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data.get("backend"), "online")
            self.assertEqual(data.get("ollama"), "offline")
            self.assertIn(data.get("livekit"), ("configured", "offline", "removed (local voice active)", "not configured"))

    def test_status_when_ollama_online_returns_200_and_online(self):
        """When Ollama is responding, /status must return HTTP 200 with ollama=online."""
        with patch("main.ollama.list", return_value={"models": []}):
            resp = self.client.get("/status")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data.get("backend"), "online")
            self.assertEqual(data.get("ollama"), "online")

    def test_status_logging_does_not_raise_nameerror(self):
        """Ensure logging in /status error handler works cleanly without NameError."""
        with patch("main.ollama.list", side_effect=Exception("Test error")):
            with patch.object(main.logger, "warning") as mock_warn:
                resp = self.client.get("/status")
                self.assertEqual(resp.status_code, 200)
                mock_warn.assert_called_once()
                self.assertIn("Ollama check failed", mock_warn.call_args[0][0])

    def test_status_offloads_ollama_list_to_thread(self):
        """Ensure ollama.list is dispatched to a background thread to prevent event loop blocking."""
        with patch("asyncio.to_thread", new_callable=AsyncMock) as mock_to_thread:
            mock_to_thread.return_value = {"models": []}
            resp = self.client.get("/status")
            self.assertEqual(resp.status_code, 200)
            mock_to_thread.assert_called_once_with(main.ollama.list)


class TestScreenAnalysisContextFix(unittest.IsolatedAsyncioTestCase):
    async def test_screen_analysis_handles_context_without_nameerror(self):
        """Ensure _handle_phase3_intent with SCREEN_ANALYSIS obtains current_context cleanly without NameError."""
        fake_tool_outcome = {
            "status": "ok",
            "result": {
                "available": True,
                "window_title": "Visual Studio Code - J.A.R.V.I.S",
                "application_type": "CODE_EDITOR",
                "extracted_text": "def test(): pass",
                "detected_errors": [],
                "file_references": ["main.py"],
            },
        }

        with patch("tool_registry.tool_registry.run_tool", new_callable=AsyncMock) as mock_tool:
            mock_tool.return_value = fake_tool_outcome
            reply = await _handle_phase3_intent(
                routed=Intent.SCREEN_ANALYSIS,
                intent_result=MagicMock(),
                user_message="what is on my screen right now?",
                session_id="test-screen-session",
            )
            self.assertIsInstance(reply, str)
            self.assertIn("ACTIVE WINDOW", reply)
            self.assertIn("FILES REFERENCED", reply)


class TestStartupBatOllamaPreflight(unittest.TestCase):
    def test_startup_bat_contains_ollama_check_and_start(self):
        """Ensure startup.bat includes Ollama preflight check and conditional launch."""
        bat_path = os.path.join(WORKSPACE_DIR, "startup.bat")
        with open(bat_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("http://127.0.0.1:11434/api/tags", content)
        self.assertIn("ollama.exe", content)
        self.assertIn("Checking Ollama LLM server", content)


if __name__ == "__main__":
    unittest.main()

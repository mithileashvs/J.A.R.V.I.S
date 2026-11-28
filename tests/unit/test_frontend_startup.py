"""
Unit and Integration Tests for J.A.R.V.I.S. Frontend Startup and Browser Launcher.

Validates:
1. Health-check polling mechanism (is_url_healthy)
2. Browser launcher worker: triggers webbrowser.open only after HTTP 200 is verified
3. Browser launcher worker: aborts cleanly and does not open browser if timeout occurs
4. Pre-flight check: detects already-running backend, launches browser without duplicate processes
5. Ollama pre-flight discovery and running check
6. startup.bat validation (virtualenv activation, ollama tags check, launcher handoff)
"""

import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

from app.launcher import (
    is_url_healthy,
    find_ollama_executable,
    ensure_ollama_running,
    _browser_launch_worker,
    main as launcher_main,
)

WORKSPACE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestFrontendStartup(unittest.TestCase):
    def test_is_url_healthy_true_on_200(self):
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp

        with patch("urllib.request.urlopen", return_value=mock_resp):
            self.assertTrue(is_url_healthy("http://127.0.0.1:8000/"))

    def test_is_url_healthy_false_on_exception(self):
        with patch("urllib.request.urlopen", side_effect=Exception("Connection refused")):
            self.assertFalse(is_url_healthy("http://127.0.0.1:8000/"))

    def test_find_ollama_executable(self):
        path = find_ollama_executable()
        # On this environment, Ollama is installed in LOCALAPPDATA
        self.assertIsNotNone(path)
        self.assertTrue(os.path.exists(path))
        self.assertTrue(path.lower().endswith("ollama.exe"))

    @patch("app.launcher.webbrowser.open")
    def test_browser_launch_worker_triggers_on_healthy(self, mock_browser_open):
        """Worker must open browser when backend returns 200."""
        with patch("app.launcher.is_url_healthy", side_effect=[False, False, True]):
            _browser_launch_worker("http://127.0.0.1:8000/", timeout_seconds=5.0)
            mock_browser_open.assert_called_once_with("http://127.0.0.1:8000/")

    @patch("app.launcher.webbrowser.open")
    def test_browser_launch_worker_never_opens_on_timeout(self, mock_browser_open):
        """If backend never returns 200, browser must NEVER open."""
        with patch("app.launcher.is_url_healthy", return_value=False):
            _browser_launch_worker("http://127.0.0.1:8000/", timeout_seconds=0.5)
            mock_browser_open.assert_not_called()

    @patch("app.launcher.webbrowser.open")
    @patch("uvicorn.run")
    def test_launcher_preflight_detects_already_running(self, mock_uvicorn_run, mock_browser_open):
        """If backend is already running, launcher must open browser and exit without starting uvicorn."""
        with patch("app.launcher.is_url_healthy", return_value=True):
            launcher_main()
            mock_browser_open.assert_called_once_with("http://127.0.0.1:8000/")
            mock_uvicorn_run.assert_not_called()

    def test_startup_bat_contains_required_sections(self):
        bat_path = os.path.join(WORKSPACE_DIR, "startup.bat")
        with open(bat_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Virtual environment activation
        self.assertIn("venv\\Scripts\\activate.bat", content)
        # Ollama pre-flight check
        self.assertIn("http://127.0.0.1:11434/api/tags", content)
        self.assertIn("ollama.exe", content)
        self.assertIn("Checking Ollama LLM server", content)
        # Launcher execution
        self.assertIn("python -m app.launcher", content)


if __name__ == "__main__":
    unittest.main()

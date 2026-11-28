"""
tests/security/test_s13_cloud_control.py - S13 Cloud-Use Control and Off-Laptop Data Boundaries.
"""

import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.config import CLOUD_USE_ENABLED, OFF_LAPTOP_FEATURES
from app.ai.gemini_provider import GeminiProvider


class TestS13CloudControl:
    def test_cloud_use_default_off(self):
        """By default, cloud use is strictly disabled (zero data off laptop)."""
        assert CLOUD_USE_ENABLED is False

    def test_off_laptop_features_registry(self):
        """Setting lists all features that send data off laptop."""
        assert "groq_stt" in OFF_LAPTOP_FEATURES
        assert "gemini_llm_fallback" in OFF_LAPTOP_FEATURES
        assert "gemini_tts" in OFF_LAPTOP_FEATURES

    def test_no_cloud_call_when_disabled(self):
        """When CLOUD_USE_ENABLED is False, provider refuses transmission without network calls."""
        with patch("app.config.CLOUD_USE_ENABLED", False), \
             patch("httpx.Client.post") as mock_post:
            provider = GeminiProvider(api_key="valid-secret-key")
            assert provider.is_available is False
            res = provider.generate_content("What is Python?")
            assert res is None
            mock_post.assert_not_called()

    def test_cloud_settings_api_endpoint(self):
        """GET /api/settings/cloud exposes off-laptop feature registry."""
        client = TestClient(app)
        resp = client.get("/api/settings/cloud")
        assert resp.status_code == 200
        data = resp.json()
        assert "cloud_use_enabled" in data
        assert "features" in data
        assert "gemini_llm_fallback" in data["features"]

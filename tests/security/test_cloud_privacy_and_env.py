import os
import pytest
from app.ai.gemini_provider import contains_sensitive_data, GeminiProvider
from app.tools.terminal_tools import get_sanitized_subprocess_env


def test_sensitive_patterns_detection():
    # Credentials & Tokens
    assert contains_sensitive_data("my api_key is secret123") is True
    assert contains_sensitive_data("export GMAIL_APP_PASSWORD=abcdef") is True
    assert contains_sensitive_data("Authorization: Bearer 1234567890abcdef123456") is True
    assert contains_sensitive_data("token ghp_123456789012345678901234") is True
    assert contains_sensitive_data("aws_key: AKIAIOSFODNN7EXAMPLE") is True
    assert contains_sensitive_data("-----BEGIN RSA PRIVATE KEY-----") is True
    assert contains_sensitive_data("check file id_ed25519") is True
    assert contains_sensitive_data("postgres://user:pass@localhost:5432/db") is True

    # Sensitive paths & DB
    assert contains_sensitive_data("stored in jarvis_memory.db") is True
    assert contains_sensitive_data("file is in C:\\Users\\Administrator\\Desktop") is True
    assert contains_sensitive_data("system path /etc/shadow") is True
    assert contains_sensitive_data("in .env file") is True

    # Benign text
    assert contains_sensitive_data("What is the capital of France?") is False
    assert contains_sensitive_data("Explain quicksort in Python.") is False

    # Private context: Memories, Documents, Terminal output, Source code
    assert contains_sensitive_data("# Recalled Facts\nUser likes dark mode") is True
    assert contains_sensitive_data("=== BEGIN UNTRUSTED DOCUMENT CONTENT ===\nsecret report") is True
    assert contains_sensitive_data("CommandResult(stdout='files in dir')") is True
    assert contains_sensitive_data("app/core/network_security.py") is True
    assert contains_sensitive_data("def process_payload(data: dict) -> bool:") is True


@pytest.mark.asyncio
async def test_gemini_provider_privacy_gate(monkeypatch):
    import app.config as cfg
    monkeypatch.setattr(cfg, "CLOUD_USE_ENABLED", True)
    monkeypatch.setattr(cfg, "GEMINI_ENABLED", True)

    provider = GeminiProvider(api_key="synthetic_fake_key_123456")

    # Sensitive credentials blocked
    assert provider.generate_content("Here is my api_key: 12345") is None
    assert await provider.async_generate_content("My db is postgres://user:pass@host/db") is None

    # Private memories blocked
    assert provider.generate_content("Question", messages=[{"role": "user", "content": "# Recalled Facts: private data"}]) is None

    # Uploaded document attachments blocked
    assert provider.generate_content("Question", messages=[{"role": "user", "content": "=== BEGIN UNTRUSTED DOCUMENT CONTENT ==="}]) is None

    # Terminal output blocked
    assert provider.generate_content("Question", messages=[{"role": "user", "content": "CommandResult: stdout=error"}]) is None

    # Local-only mode: CLOUD_USE_ENABLED=False must refuse all calls
    monkeypatch.setattr(cfg, "CLOUD_USE_ENABLED", False)
    assert provider.generate_content("What is 2 + 2?") is None
    assert await provider.async_generate_content("What is 2 + 2?") is None


def test_subprocess_env_sanitization(monkeypatch):
    monkeypatch.setenv("API_KEY", "sensitive_master_key")
    monkeypatch.setenv("GEMINI_API_KEY", "sensitive_gemini_key")
    monkeypatch.setenv("GROQ_API_KEY", "sensitive_groq_key")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "sensitive_email_pass")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost/db")
    # Synthetic unfamiliar secrets with names that a denylist would miss
    monkeypatch.setenv("UNFAMILIAR_VENDOR_SECRET_ABC", "unfamiliar_secret")
    monkeypatch.setenv("CUSTOM_CREDENTIAL_KEY_XYZ", "custom_credential")
    monkeypatch.setenv("SYNTHETIC_BEARER_TOKEN", "synthetic_token")
    # Legitimate system variables
    monkeypatch.setenv("SYSTEMROOT", "C:\\Windows")
    monkeypatch.setenv("TEMP", "C:\\Temp")

    sanitized = get_sanitized_subprocess_env()

    # All known and unfamiliar secrets must be excluded
    assert "API_KEY" not in sanitized
    assert "GEMINI_API_KEY" not in sanitized
    assert "GROQ_API_KEY" not in sanitized
    assert "GMAIL_APP_PASSWORD" not in sanitized
    assert "DATABASE_URL" not in sanitized
    assert "UNFAMILIAR_VENDOR_SECRET_ABC" not in sanitized
    assert "CUSTOM_CREDENTIAL_KEY_XYZ" not in sanitized
    assert "SYNTHETIC_BEARER_TOKEN" not in sanitized

    # Allowed safe OS variables must be retained
    assert sanitized.get("SYSTEMROOT") == "C:\\Windows"
    assert sanitized.get("TEMP") == "C:\\Temp"

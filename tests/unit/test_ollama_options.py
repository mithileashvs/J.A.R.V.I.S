"""
Unit tests for app.ai.ollama_options.
Verifies unified option defaults (num_ctx=2048, DEFAULT_KEEP_ALIVE='60m'),
purpose-based option merging without keep_alive leakage into `options` or
runner-option overrides, and thread-safe client instance caching.

Note (Phase 4.6): Earlier assertions in this file expected `keep_alive` inside
`options` (`options["keep_alive"] == "60m"`) and allowed overriding `num_ctx` to
`4096`. Both assertions reflected the Phase 4.5 bug fixed in Phase 4.6: Ollama's
`/api/chat` rejects `keep_alive` inside `options` (`invalid option provided
option=keep_alive`), and varying `num_ctx` across subsystems triggers
`llama-server.exe` runner restarts.
"""

import pytest
from app.ai.ollama_options import (
    DEFAULT_NUM_CTX,
    DEFAULT_KEEP_ALIVE,
    DEFAULT_TEMPERATURE,
    get_ollama_options,
    get_ollama_client,
)


def test_default_options():
    options = get_ollama_options()
    assert options["num_ctx"] == 2048
    assert "keep_alive" not in options
    assert options["temperature"] == 0.7
    assert DEFAULT_NUM_CTX == 2048
    assert DEFAULT_KEEP_ALIVE == "60m"


def test_options_override_merging():
    # Override allowed sampling keys (temperature, num_predict) while locking runner options
    custom = get_ollama_options("chat", {"temperature": 0.2, "num_predict": 100})
    assert custom["num_ctx"] == 2048
    assert "keep_alive" not in custom
    assert custom["temperature"] == 0.2
    assert custom["num_predict"] == 100

    # Runner-affecting options and keep_alive inside overrides must be rejected
    with pytest.raises(ValueError):
        get_ollama_options("chat", {"num_ctx": 4096})

    with pytest.raises(ValueError):
        get_ollama_options("chat", {"keep_alive": "10m"})


def test_ollama_client_caching():
    # Verify same timeout key returns the identical client instance
    client_8a = get_ollama_client(8.0)
    client_8b = get_ollama_client(8.0)
    assert client_8a is client_8b

    client_60a = get_ollama_client(60.0)
    client_60b = get_ollama_client(60.0)
    assert client_60a is client_60b
    assert client_60a is not client_8a

    # Verify timeout matches historical app/pipeline.py (connect=5.0s, read=t_key) and no retries added
    import httpx
    assert client_8a._client.timeout == httpx.Timeout(timeout=8.0, connect=5.0)
    assert client_60a._client.timeout == httpx.Timeout(timeout=60.0, connect=5.0)
    assert getattr(client_60a._client._transport._pool, "_retries", 0) == 0

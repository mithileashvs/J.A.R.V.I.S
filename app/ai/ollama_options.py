"""
Unified Ollama options and client lifecycle management.

Prevents Ollama model-runner restarts by enforcing uniform runner-affecting options
(e.g. num_ctx=2048) across all subsystems, keeping keep_alive top-level only, and
managing thread-safe client instances with bounded timeouts without mutating global state.
"""

import threading
from typing import Any, Optional, Union
import httpx
import ollama

DEFAULT_NUM_CTX: int = 2048
DEFAULT_KEEP_ALIVE: str = "60m"
DEFAULT_TEMPERATURE: float = 0.7

# Runner-affecting options locked uniformly across all Ollama calls to prevent
# llama-server.exe runner reloads/restarts when switching subsystems.
RUNNER_OPTIONS: dict[str, int] = {
    "num_ctx": DEFAULT_NUM_CTX,
}

LOCKED_RUNNER_KEYS: frozenset[str] = frozenset({
    "num_ctx",
    "num_batch",
    "num_gpu",
    "num_thread",
    "use_mmap",
    "use_mlock",
    "low_vram",
    "main_gpu",
    "num_keep",
    "f16_kv",
    "vocab_only",
    "numa",
    "rope_frequency_base",
    "rope_frequency_scale",
    "flash_attention",
    "kv_cache_type",
})

ALLOWED_SAMPLING_KEYS: frozenset[str] = frozenset({
    "temperature",
    "num_predict",
    "top_p",
    "top_k",
    "repeat_penalty",
    "seed",
    "stop",
    "min_p",
})

PURPOSE_SAMPLING_DEFAULTS: dict[str, dict[str, Any]] = {
    "chat": {"temperature": DEFAULT_TEMPERATURE},
    "warm_up": {"temperature": DEFAULT_TEMPERATURE, "num_predict": 5},
    "classifier": {"temperature": 0.0, "num_predict": 30},
    "vision": {"temperature": 0.6, "num_predict": 900},
    "code": {"temperature": 0.2},
    "code_generation": {"temperature": 0.2},
    "code_explain": {"temperature": DEFAULT_TEMPERATURE, "num_predict": 300},
    "document": {"temperature": DEFAULT_TEMPERATURE},
    "research": {"temperature": DEFAULT_TEMPERATURE},
    "study": {"temperature": 0.4, "num_predict": 1200},
    "voice": {"temperature": DEFAULT_TEMPERATURE},
    "benchmark_eval": {"temperature": 0.0, "num_predict": 1},
}

_client_cache: dict[float, ollama.Client] = {}
_client_lock = threading.Lock()


def get_ollama_options(
    purpose: Union[str, dict, None] = "chat",
    overrides: Optional[dict] = None,
) -> dict:
    """
    Returns unified Ollama `options` for a given call purpose with locked runner
    settings (num_ctx=2048) and per-purpose sampling defaults.

    `keep_alive` is intentionally excluded from the returned `options` dict because
    Ollama treats `keep_alive` inside `options` as an invalid runner option; callers
    must pass `keep_alive=DEFAULT_KEEP_ALIVE` at the top level instead.
    """
    if isinstance(purpose, dict):
        if overrides is not None:
            raise ValueError("Cannot pass a dict as both `purpose` and `overrides`")
        overrides = purpose
        purpose = "chat"
    elif purpose is None:
        purpose = "chat"

    if purpose not in PURPOSE_SAMPLING_DEFAULTS:
        raise ValueError(
            f"Unknown Ollama purpose {purpose!r}; expected one of {sorted(PURPOSE_SAMPLING_DEFAULTS)}"
        )

    options: dict[str, Any] = {
        **RUNNER_OPTIONS,
        **PURPOSE_SAMPLING_DEFAULTS[purpose],
    }

    if overrides:
        for key, value in overrides.items():
            if key == "keep_alive":
                raise ValueError(
                    "`keep_alive` must be passed top-level to Ollama, not inside `options`"
                )
            if key in LOCKED_RUNNER_KEYS:
                raise ValueError(
                    f"Runner-affecting option {key!r} is locked across subsystems and cannot be overridden"
                )
            if key not in ALLOWED_SAMPLING_KEYS:
                raise ValueError(
                    f"Option {key!r} is not an allowed per-call sampling override"
                )
            options[key] = value

    return options


def get_ollama_client(timeout: float = 60.0) -> ollama.Client:
    """
    Returns an ollama.Client instance configured with the specified read/write/pool
    timeout and bounded 5.0s connect timeout (matching app/pipeline.py's historical
    httpx.Timeout(timeout=60.0, connect=5.0) and zero extra retries).
    Caches clients for common timeouts without mutating global state.
    """
    t_key = round(float(timeout), 2)
    with _client_lock:
        if t_key not in _client_cache:
            _client_cache[t_key] = ollama.Client(
                timeout=httpx.Timeout(timeout=t_key, connect=min(5.0, t_key))
            )
        return _client_cache[t_key]

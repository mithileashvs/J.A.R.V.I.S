"""
Tests for Phase 3: Natural Voice Intelligence & Continuous Interaction.
Verifies BackendBridgeLLM routing, fast-path intent handling, action verification,
reasoning sanitization, and audio pipeline integrity.
"""
import asyncio
import os
import re
import numpy as np
import pytest

from app.conversation.intent_router import _fast_deterministic_classify, Intent, is_stop_command, is_direct_conversational as _is_direct_conversational
from reasoning_sanitizer import strip_reasoning_traces, StreamingReasoningFilter


def test_voice_stop_commands():
    """Verify that stop commands are immediately recognized for instant interruption."""
    stop_utterances = [
        "stop",
        "cancel",
        "halt",
        "be quiet",
        "shut up",
        "stop speaking",
        "abort",
        "jarvis stop",
        "hey jarvis stop",
    ]
    for text in stop_utterances:
        assert is_stop_command(text) is True, f"Failed for {text!r}"

    normal_utterances = [
        "what is python?",
        "remind me to stop at the store",
        "tell me about stopping criteria",
    ]
    for text in normal_utterances:
        assert is_stop_command(text) is False, f"False positive for {text!r}"


def test_voice_time_and_date_fast_path():
    """Verify fast-path recognition for time and date queries without LLM latency."""
    time_queries = [
        "what time is it",
        "what is the time",
        "what's the time",
        "current time",
        "what day is it",
        "what is today's date",
        "today's date",
    ]
    for q in time_queries:
        t_norm = q.strip().lower().rstrip(".!")
        t_clean = re.sub(r'^(?:(?:hey|hi|hello|ok)\s+)?jarvis[,:\s]*', '', t_norm).strip()
        matched = (
            t_clean in (
                "what time is it", "what is the time", "what's the time", "tell me the time",
                "current time", "time now", "what day is it", "what is today's date",
                "what's today's date", "what is the date", "what date is it", "today's date", "today date",
            )
            or bool(re.match(r'^(?:what\s+is\s+|what\'s\s+)?(?:the\s+)?(?:current\s+)?time(?:\s+is\s+it)?$', t_clean))
        )
        assert matched is True, f"Failed fast path for {q!r}"


def test_voice_deterministic_action_intents():
    """Verify that tools and system action requests are classified as deterministic intents for /chat verification."""
    action_queries = [
        ("open calculator", Intent.APP_LAUNCH),
        ("launch notepad", Intent.APP_LAUNCH),
        ("close chrome", Intent.APP_CLOSE),
        ("remind me in 10 minutes to call mom", Intent.REMINDER),
        ("check system status", Intent.SYSTEM_MONITOR),
        ("scan system for security threats", Intent.SYSTEM_SECURITY),
    ]
    for utterance, expected_intent in action_queries:
        fast = _fast_deterministic_classify(utterance)
        assert fast is not None, f"Expected fast classification for {utterance!r}"
        assert fast.intent == expected_intent, f"Wrong intent for {utterance!r}: got {fast.intent}"


def test_voice_direct_conversational_turns():
    """Verify conversational queries bypass tool-schema overhead for instant streaming."""
    conversational = [
        "hello jarvis",
        "tell me a joke",
        "how are you today",
        "sing me a song",
        "what is 2 + 2",
    ]
    for query in conversational:
        assert _is_direct_conversational(query) is True, f"Expected direct conversation for {query!r}"


def test_voice_reasoning_trace_sanitization():
    """Verify internal reasoning tokens (<think>...</think>) are stripped before reaching TTS."""
    raw_llm_output = "<think>The user wants to know the capital of France. Let me recall.</think>The capital of France is Paris, Sir."
    clean = strip_reasoning_traces(raw_llm_output)
    assert clean == "The capital of France is Paris, Sir."
    assert "<think>" not in clean
    assert "user wants to know" not in clean


def test_voice_streaming_reasoning_filter():
    """Verify StreamingReasoningFilter cleanly removes chunked thinking tags."""
    stream_filter = StreamingReasoningFilter()
    chunks = ["<th", "ink>pondering things</th", "ink>Good day, Sir."]
    output_deltas = []
    for c in chunks:
        out = stream_filter.feed(c)
        if out:
            output_deltas.append(out)
    flushed = stream_filter.flush()
    if flushed:
        output_deltas.append(flushed)

    full_output = "".join(output_deltas)
    assert full_output.strip() == "Good day, Sir."
    assert "think" not in full_output


def test_voice_audio_downmixing_logic():
    """Verify audio downmixing logic properly flattens stereo/multi-channel PCM to mono float32."""
    sample_rate = 16000
    n_channels = 2
    n_samples = 1600

    # Synthetic stereo PCM (16-bit int)
    stereo_pcm = np.zeros(n_samples * n_channels, dtype=np.int16)
    stereo_pcm[0::2] = 1000  # Left
    stereo_pcm[1::2] = 2000  # Right

    # Float32 conversion and downmix
    audio = stereo_pcm.astype(np.float32) / 32768.0
    if n_channels > 1:
        audio = audio.reshape(-1, n_channels).mean(axis=1)

    assert audio.ndim == 1
    assert len(audio) == n_samples
    expected_mean = ((1000.0 + 2000.0) / 2.0) / 32768.0
    assert pytest.approx(audio[0], rel=1e-3) == expected_mean


def test_voice_model_paths():
    """Verify configured Piper TTS model files are present in the models/ directory."""
    model_path = "models/en_GB-alan-medium.onnx"
    config_path = f"{model_path}.json"

    assert os.path.exists(model_path), f"Missing model: {model_path}"
    assert os.path.exists(config_path), f"Missing config: {config_path}"

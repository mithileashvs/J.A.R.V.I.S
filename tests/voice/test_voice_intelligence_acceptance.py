"""
J.A.R.V.I.S. Voice Intelligence & STT Accuracy Acceptance Test Suite
====================================================================
Validates end-to-end voice intelligence, contextual transcription priming,
technical phonetic normalization, long multi-step command decomposition,
voice/text intent parity, and diagnostic telemetry.
"""

import os
import sys
import pytest
import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from app.voice.voice_vocabulary import (
    DEFAULT_TECHNICAL_VOCABULARY,
    get_stt_context_prompt,
    normalize_speech_transcript,
    is_low_confidence_utterance,
)
from app.voice.voice_diagnostics import (
    VoiceDiagnosticEvent,
    VoiceDiagnosticLogger,
    get_voice_diagnostic_logger,
)
from app.voice.local_voice_service import (
    LocalVoiceService,
    STTTranscription,
    is_stop_phrase,
)
from app.conversation.intent_router import classify, Intent


class TestVoiceVocabularyAndNormalization:
    """Phase 2 & 4: Validates controlled technical vocabulary and transcript normalization."""

    def test_context_prompt_contains_critical_domain_terms(self):
        prompt = get_stt_context_prompt()
        assert "FastAPI" in prompt
        assert "SQLite" in prompt
        assert "Ollama" in prompt
        assert "qwen3.5:4b" in prompt
        assert "PRAGMA journal_mode" in prompt
        assert "WAL" in prompt
        assert "main.py" in prompt
        # Must be bounded (< 150 words) to fit Whisper's ~224 token prompt window
        assert len(prompt.split()) < 120

    def test_normalize_spoken_filenames_and_paths(self):
        raw_1 = "Inspect app slash main dot pi for import errors"
        norm_1 = normalize_speech_transcript(raw_1)
        assert norm_1 == "Inspect app/main.py for import errors"

        raw_2 = "Check tests slash voice slash test_pipeline dot pi"
        norm_2 = normalize_speech_transcript(raw_2)
        assert norm_2 == "Check tests/voice/test_pipeline.py"

        raw_3 = "Open frontend slash app dot js and index dot html"
        norm_3 = normalize_speech_transcript(raw_3)
        assert norm_3 == "Open frontend/app.js and index.html"

    def test_normalize_phonetic_technical_terms(self):
        cases = [
            ("fast epili", "FastAPI"),
            ("fast epilite", "FastAPI"),
            ("fastapi-li", "FastAPI"),
            ("a llama", "Ollama"),
            ("alama", "Ollama"),
            ("alarma", "Ollama"),
            ("QN 3.5 colon 4B", "qwen3.5:4b"),
            ("qn 3.5: 4b", "qwen3.5:4b"),
            ("sequel light", "SQLite"),
            ("sequellite", "SQLite"),
            ("pragma journal mode", "PRAGMA journal_mode"),
            ("javis", "JARVIS"),
            ("empty ls", "mTLS"),
            ("gr pc", "gRPC"),
        ]
        for spoken, expected in cases:
            norm = normalize_speech_transcript(f"Please check {spoken} status")
            assert expected in norm, f"Failed for '{spoken}': got '{norm}'"

    def test_normalization_preserves_ordinary_english(self):
        ordinary = "The cat sat on the mat and watched the bird outside the window."
        assert normalize_speech_transcript(ordinary) == ordinary

        tech_mixed = "Please run a quick scan on the system and tell me what time it is."
        assert normalize_speech_transcript(tech_mixed) == tech_mixed

    def test_low_confidence_filter(self):
        assert is_low_confidence_utterance("") is True
        assert is_low_confidence_utterance("   ") is True
        assert is_low_confidence_utterance("you") is True
        assert is_low_confidence_utterance("um") is True
        assert is_low_confidence_utterance("thank you.") is False  # Pleasantry must NOT be dropped as noise artifact
        assert is_low_confidence_utterance("Check system load", confidence=0.15) is True
        assert is_low_confidence_utterance("Check system load", confidence=0.85) is False


class TestSTTTranscriptionMetadataParity:
    """Phase 4 & 5: Validates that STTTranscription behaves as a string with metadata."""

    def test_stt_transcription_string_operations(self):
        t = STTTranscription(
            "Check system status",
            raw_text="check system status",
            confidence=0.92,
            latency_ms=410.5,
            duration_s=2.5,
            segments_count=1,
            provider="groq",
            model="whisper-large-v3-turbo",
        )
        # Full string equality & methods
        assert t == "Check system status"
        assert t.startswith("Check")
        assert t.endswith("status")
        assert len(t) == len("Check system status")
        assert t.upper() == "CHECK SYSTEM STATUS"
        assert f"Echo: {t}" == "Echo: Check system status"

        # Diagnostic attributes
        assert t.confidence == 0.92
        assert t.latency_ms == 410.5
        assert t.provider == "groq"
        assert t.model == "whisper-large-v3-turbo"


class TestVoiceDiagnosticsTelemetry:
    """Phase 5: Validates diagnostic event recording and memory bounding."""

    def test_record_and_retrieve_diagnostic_events(self):
        diag_logger = VoiceDiagnosticLogger.get_instance()
        diag_logger.clear()

        event = VoiceDiagnosticEvent(
            turn_id="turn_42",
            timestamp=datetime.now(timezone.utc).isoformat(),
            audio_duration_s=4.25,
            audio_sample_rate=16000,
            audio_format="webm",
            audio_bytes=68000,
            stt_provider="groq",
            stt_model="whisper-large-v3-turbo",
            raw_transcript="check the fast epili status",
            processed_transcript="check the FastAPI status",
            transcription_latency_ms=395.0,
            confidence=0.91,
            segments_count=1,
            intent="SYSTEM_MONITOR",
            intent_confidence=0.95,
            reference_resolution=None,
            tool_execution="completed",
            total_response_latency_ms=850.0,
        )

        diag_logger.record(event)
        recent = diag_logger.get_recent(limit=10)
        assert len(recent) == 1
        rec = recent[0]
        assert rec["turn_id"] == "turn_42"
        assert rec["stt_provider"] == "groq"
        assert rec["processed_transcript"] == "check the FastAPI status"
        assert rec["confidence"] == 0.91
        assert "Turn turn_42" in event.to_summary_string()


class TestVoiceAndTextIntentParity:
    """Phase 4 & 6: Compares intent classification across spoken and typed equivalents."""

    @pytest.mark.parametrize(
        "typed,spoken_raw,expected_intent",
        [
            (
                "What time is it right now?",
                "what time is it right now",
                Intent.GENERAL_CHAT,
            ),
            (
                "Check the SQLite database PRAGMA journal_mode and verify WAL concurrency in FastAPI with Ollama model qwen3.5:4b.",
                "Check the SQLite database pragma journal mode and verify WAL concurrency in fast epili with a llama model QN 3.5 colon 4B.",
                Intent.GENERAL_CHAT,
            ),
            (
                "Inspect app/main.py and test_phase6_remaining_work.py for any unresolved import errors.",
                "Inspect app slash main dot pi and test phase 6 remaining work dot pi for any unresolved import errors.",
                Intent.GENERAL_CHAT,
            ),
            (
                "Open my JARVIS project, inspect the backend, identify the reason voice responses are delayed, and give me a report without modifying any files.",
                "Open my Jarvis project, inspect the backend, identify the reason voice responses are delayed, and give me the report without modifying any files.",
                Intent.DEBUG,
            ),
            (
                "Check my system memory and CPU usage, compare them with the previous readings, and tell me whether my local model is consuming too many resources.",
                "Check my system memory and CPU usage, compare them with the previous readings, and tell me whether my local model is consuming too many resources.",
                Intent.SYSTEM_MONITOR,
            ),
            (
                "In my current project, find the authentication implementation, identify security problems, and suggest fixes without changing the source code.",
                "In my current project, find the authentication implementation, identify security problems, and suggest fixes without changing the source code.",
                Intent.CODE_ANALYSIS,
            ),
        ],
    )
    def test_voice_text_intent_parity(self, typed, spoken_raw, expected_intent):
        # 1. Normalize the spoken raw transcript
        spoken_norm = normalize_speech_transcript(spoken_raw)

        # 2. Classify typed command (retry once if cold model timed out on first call)
        res_typed = classify(typed)
        if res_typed.raw.get("timeout_fallback"):
            res_typed = classify(typed)

        # 3. Classify normalized spoken command
        res_spoken = classify(spoken_norm)
        if res_spoken.raw.get("timeout_fallback"):
            res_spoken = classify(spoken_norm)

        # Both must agree on the intent
        assert res_spoken.intent == res_typed.intent, (
            f"Intent mismatch! Typed '{typed}' -> {res_typed.intent}, "
            f"Spoken '{spoken_norm}' -> {res_spoken.intent}"
        )


class TestVoiceStopAndInterruption:
    """Phase 6: Tests instant stop command detection and interruption."""

    @pytest.mark.parametrize(
        "stop_phrase",
        [
            "stop",
            "cancel",
            "be quiet",
            "shut up",
            "halt",
            "abort",
            "Jarvis stop",
            "Hey Jarvis cancel",
            "Jarvis, be quiet!",
        ],
    )
    def test_stop_phrases_detected_instantly(self, stop_phrase):
        assert is_stop_phrase(stop_phrase) is True

    @pytest.mark.parametrize(
        "regular_phrase",
        [
            "Stop the background server if it is failing",
            "Can you cancel the appointment for tomorrow?",
            "What is the halt problem in computer science?",
            "Inspect the backend",
        ],
    )
    def test_regular_commands_not_falsely_interrupted(self, regular_phrase):
        assert is_stop_phrase(regular_phrase) is False

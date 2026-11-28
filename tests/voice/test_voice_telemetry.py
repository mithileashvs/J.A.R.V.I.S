"""
Unit tests for Voice Telemetry & Self-Diagnostic (Task 6).
Validates:
1. Writing VoiceDiagnosticEvent to memory ring buffer and JSONL log file.
2. Log file rotation when size exceeds max_bytes.
3. GET /api/voice/diagnostics endpoint returns events newest-first.
4. scripts/voice_report.py loads and formats ASCII table with summary statistics.
"""

import os
import json
import tempfile
import pytest
from datetime import datetime, timezone
from fastapi.testclient import TestClient

from app.main import app
from app.voice.voice_diagnostics import (
    VoiceDiagnosticEvent,
    VoiceDiagnosticLogger,
    get_voice_diagnostic_logger,
)
from scripts.voice_report import format_table, load_events


@pytest.fixture
def temp_diag_logger():
    """Provides a VoiceDiagnosticLogger with a temporary file and low rotation threshold."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_file = os.path.join(tmpdir, "voice_test.jsonl")
        logger = VoiceDiagnosticLogger(capacity=50, log_file=log_file, max_bytes=800)
        yield logger, log_file


def test_record_diagnostic_event(temp_diag_logger):
    """1. Test recording VoiceDiagnosticEvent with full stage breakdown."""
    logger, log_file = temp_diag_logger
    event = VoiceDiagnosticEvent(
        turn_id="turn-test-101",
        timestamp=datetime.now(timezone.utc).isoformat(),
        audio_duration_s=2.45,
        endpoint_wait_ms=420.0,
        upload_ms=35.0,
        stt_provider="groq",
        stt_model="whisper-large-v3-turbo",
        stt_ms=180.5,
        stt_confidence=0.96,
        raw_transcript="open vs code",
        normalized_transcript="open VS Code",
        normalize_ms=1.5,
        intent="APP_LAUNCH",
        intent_confidence=0.98,
        classify_ms=22.0,
        execution_path="tool",
        llm_ttft_ms=310.0,
        tts_engine="piper",
        first_audio_ms=480.0,
        total_ms=750.0,
        turn_source="browser_hud",
        continued=False,
        gated=False,
        normalization_log=[("vs code", "VS Code")],
        cancelled=False,
    )

    logger.record(event)

    # In-memory retrieval
    recent = logger.get_recent(limit=10)
    assert len(recent) == 1
    assert recent[0]["turn_id"] == "turn-test-101"
    assert recent[0]["intent"] == "APP_LAUNCH"
    assert recent[0]["stt_ms"] == 180.5
    assert recent[0]["llm_ttft_ms"] == 310.0
    assert recent[0]["first_audio_ms"] == 480.0

    # Disk file retrieval
    assert os.path.exists(log_file)
    with open(log_file, "r", encoding="utf-8") as f:
        lines = f.readlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["turn_id"] == "turn-test-101"
    assert data["execution_path"] == "tool"


def test_log_rotation_at_max_bytes(temp_diag_logger):
    """2. Test log rotation when JSONL file exceeds threshold (max_bytes=800)."""
    logger, log_file = temp_diag_logger

    # Each event writes ~450 bytes of JSON
    for i in range(5):
        ev = VoiceDiagnosticEvent(
            turn_id=f"rot-turn-{i}",
            timestamp=datetime.now(timezone.utc).isoformat(),
            audio_duration_s=1.5,
            stt_ms=100.0,
            total_ms=300.0,
            intent="GENERAL_CHAT",
            raw_transcript="test message",
            normalized_transcript="test message",
        )
        logger.record(ev)

    # Backup file .1 should have been created
    backup_file = log_file + ".1"
    assert os.path.exists(backup_file), "Expected rotated backup log file .1 to exist"
    assert os.path.exists(log_file), "Active log file must still exist after rotation"


def test_get_diagnostics_endpoint():
    """3. Test GET /api/voice/diagnostics returns newest events first."""
    diag = get_voice_diagnostic_logger()
    ev1 = VoiceDiagnosticEvent(
        turn_id="turn-ep-1",
        timestamp="2026-11-02T10:00:00Z",
        audio_duration_s=1.0,
        stt_ms=120.0,
        total_ms=400.0,
        intent="GENERAL_CHAT",
        raw_transcript="first",
        normalized_transcript="first",
    )
    ev2 = VoiceDiagnosticEvent(
        turn_id="turn-ep-2",
        timestamp="2026-11-02T10:00:05Z",
        audio_duration_s=2.0,
        stt_ms=150.0,
        total_ms=500.0,
        intent="APP_LAUNCH",
        raw_transcript="second",
        normalized_transcript="second",
    )
    diag.record(ev1)
    diag.record(ev2)

    client = TestClient(app)
    resp = client.get("/api/voice/diagnostics?limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert "events" in body
    events = body["events"]
    assert len(events) >= 2

    # Newest must be first
    assert events[0]["turn_id"] == "turn-ep-2"
    assert events[1]["turn_id"] == "turn-ep-1"


def test_voice_report_formatter():
    """4. Test scripts/voice_report table formatting and average calculations."""
    sample_events = [
        {
            "turn_id": "turn-001",
            "audio_duration_s": 2.0,
            "stt_ms": 150.0,
            "llm_ttft_ms": 220.0,
            "first_audio_ms": 380.0,
            "total_ms": 600.0,
            "execution_path": "fast",
            "intent": "GENERAL_CHAT",
            "normalized_transcript": "What is the time?",
        },
        {
            "turn_id": "turn-002",
            "audio_duration_s": 3.0,
            "stt_ms": 250.0,
            "llm_ttft_ms": 320.0,
            "first_audio_ms": 520.0,
            "total_ms": 900.0,
            "execution_path": "tool",
            "intent": "APP_LAUNCH",
            "normalized_transcript": "Open Visual Studio Code",
        },
    ]

    table_output = format_table(sample_events)
    assert "turn_id" in table_output
    assert "audio_s" in table_output
    assert "stt_ms" in table_output
    assert "ttft_ms" in table_output
    assert "1st_audio_ms" in table_output
    assert "total_ms" in table_output
    assert "turn-001" in table_output
    assert "turn-002" in table_output
    assert "Averages (2 turns):" in table_output
    assert "Audio: 2.50s" in table_output
    assert "STT: 200.0ms" in table_output
    assert "Total: 750.0ms" in table_output

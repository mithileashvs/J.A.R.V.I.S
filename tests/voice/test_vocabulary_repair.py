"""Tests for dynamic context-driven STT prompt, spoken filename repair,
and user voice correction persistence.
"""

import pytest
import sqlite3
from fastapi.testclient import TestClient
from app.voice.voice_vocabulary import (
    build_stt_prompt,
    get_stt_context_prompt,
    get_git_branch,
    get_project_files,
    repair_filenames,
    normalize_speech_transcript,
    init_voice_corrections_db,
    record_voice_correction,
    get_voice_corrections,
)


# ── 1. Dynamic STT Context Prompt Tests ──────────────────────────────

def test_stt_prompt_contains_identity_and_branch():
    prompt = build_stt_prompt(force_refresh=True)
    assert "J.A.R.V.I.S." in prompt
    branch = get_git_branch()
    assert branch in prompt


def test_stt_prompt_contains_core_dependencies():
    prompt = build_stt_prompt(force_refresh=True)
    assert "FastAPI" in prompt
    assert "Ollama" in prompt
    assert "PyTest" in prompt
    assert "SQLite" in prompt


def test_stt_prompt_token_ceiling():
    """Prompt must strictly stay within <= 180 tokens ceiling (~650 chars / 100 words)."""
    prompt = build_stt_prompt(force_refresh=True)
    words = prompt.split()
    assert len(words) <= 120
    assert len(prompt) <= 680


def test_stt_prompt_caching_60s():
    p1 = build_stt_prompt(force_refresh=True)
    p2 = build_stt_prompt(force_refresh=False)
    assert p1 == p2


def test_get_stt_context_prompt_backwards_compatibility():
    p = get_stt_context_prompt()
    assert isinstance(p, str)
    assert len(p) > 10
    assert "J.A.R.V.I.S." in p


# ── 2. Spoken Filename Repair Tests ──────────────────────────────────

MOCK_PROJECT_FILES = [
    "app/main.py",
    "app/voice/local_voice_service.py",
    "app/voice/vad_endpointing.py",
    "app/voice/voice_vocabulary.py",
    "app/conversation/intent_router.py",
    "app/ai/llm_orchestrator.py",
    "tests/voice/test_voice_turn_control.py",
    "tests/voice/test_vad_endpointing.py",
    "tests/voice/test_continuation_gate.py",
    "config.py",
    "README.md",
]


def test_repair_spoken_slash_and_dot():
    text = "inspect app slash main dot pi"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "inspect app/main.py"


def test_repair_spoken_extension_py():
    text = "open vad_endpointing dot py"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "open vad_endpointing.py"


def test_repair_spoken_spaces_in_filename():
    text = "check local voice service.py"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "check local_voice_service.py"


def test_repair_keyword_stem_without_extension():
    text = "inspect file intent router"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "inspect file intent_router.py"


def test_repair_keyword_stem_llm_orchestrator():
    text = "read file llm orchestrator"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "read file llm_orchestrator.py"


def test_repair_keyword_stem_voice_turn_control():
    text = "check test voice turn control.py"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "check test_voice_turn_control.py"


def test_repair_fuzzy_matching_close():
    # Typo: "mainn.py" -> "main.py"
    text = "inspect app/mainn.py"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "inspect app/main.py"


def test_repair_fuzzy_basename():
    # Typo: "inten_router.py" -> "intent_router.py"
    text = "look at inten_router.py"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "look at intent_router.py"


def test_repair_ambiguous_basename_does_not_replace():
    # If two files have the exact same basename in different directories
    ambiguous_files = ["app/config.py", "scripts/config.py"]
    text = "open other/config.py"
    # Should not blindly mutate directory if ambiguous
    repaired = repair_filenames(text, project_files=ambiguous_files)
    assert repaired == "open other/config.py"


def test_repair_does_not_corrupt_ordinary_english():
    text = "I love eating apple pie on sunday"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "I love eating apple pie on sunday"


def test_repair_does_not_corrupt_general_questions():
    text = "What is recursion and how does it work in python?"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert "recursion" in repaired
    assert "python" in repaired


def test_repair_empty_text():
    assert repair_filenames("") == ""
    assert repair_filenames(None) == ""


def test_repair_markdown_and_config():
    text = "read README dot md"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "read README.md"


# ── 3. User Voice Correction Persistence Tests ───────────────────────

@pytest.fixture
def memory_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    init_voice_corrections_db(conn)
    yield conn
    conn.close()


def test_voice_correction_insert_and_count(memory_db):
    record_voice_correction("fast epili", "FastAPI", conn=memory_db)
    corrs = get_voice_corrections(conn=memory_db)
    assert len(corrs) == 1
    assert corrs[0]["original"] == "fast epili"
    assert corrs[0]["corrected"] == "FastAPI"
    assert corrs[0]["count"] == 1

    # Record same correction again: count increments
    record_voice_correction("fast epili", "FastAPI", conn=memory_db)
    corrs2 = get_voice_corrections(conn=memory_db)
    assert len(corrs2) == 1
    assert corrs2[0]["count"] == 2


def test_voice_correction_multiple_items_sorted_by_count(memory_db):
    record_voice_correction("pi torch", "PyTorch", conn=memory_db)
    record_voice_correction("flow", "TensorFlow", conn=memory_db)
    record_voice_correction("flow", "TensorFlow", conn=memory_db)

    corrs = get_voice_corrections(conn=memory_db)
    assert len(corrs) == 2
    # Highest count first
    assert corrs[0]["original"] == "flow"
    assert corrs[0]["count"] == 2
    assert corrs[1]["original"] == "pi torch"
    assert corrs[1]["count"] == 1


def test_normalize_applies_persisted_corrections(memory_db, monkeypatch):
    record_voice_correction("acme lib", "AcmeLib", conn=memory_db)
    monkeypatch.setattr("app.voice.voice_vocabulary.get_cached_corrections", lambda: get_voice_corrections(conn=memory_db))

    normalized = normalize_speech_transcript("Please install acme lib on the server")
    assert "AcmeLib" in normalized


# ── 4. API Endpoints for Corrections ─────────────────────────────────

def test_api_voice_corrections_endpoints():
    from app.main import app
    client = TestClient(app)

    # 1. Post a new correction
    post_res = client.post("/api/voice/corrections", json={"original": "pytest dash q", "corrected": "pytest -q"})
    assert post_res.status_code == 200
    assert post_res.json()["status"] == "ok"

    # 2. Get corrections list
    get_res = client.get("/api/voice/corrections")
    assert get_res.status_code == 200
    corrections = get_res.json().get("corrections", [])
    assert any(c["original"] == "pytest dash q" for c in corrections)


def test_repair_exact_relative_path():
    text = "run tests/voice/test_vad_endpointing.py"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert repaired == "run tests/voice/test_vad_endpointing.py"


def test_repair_case_insensitivity():
    text = "INSPECT APP SLASH MAIN DOT PI"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert "app/main.py" in repaired


def test_repair_punctuation_boundary():
    text = "Can you please check app/main.py?"
    repaired = repair_filenames(text, project_files=MOCK_PROJECT_FILES)
    assert "app/main.py" in repaired


def test_user_correction_takes_precedence_over_default(memory_db, monkeypatch):
    record_voice_correction("my custom ollama", "OLLAMA_SERVER_PROD", conn=memory_db)
    monkeypatch.setattr("app.voice.voice_vocabulary.get_cached_corrections", lambda: get_voice_corrections(conn=memory_db))
    res = normalize_speech_transcript("connect to my custom ollama today")
    assert "OLLAMA_SERVER_PROD" in res


@pytest.mark.asyncio
async def test_groq_stt_receives_prompt_parameter(monkeypatch):
    from app.voice.local_voice_service import LocalVoiceService
    svc = LocalVoiceService()
    captured_data = {}

    class DummyResponse:
        status_code = 200
        def json(self):
            return {"text": "hello world", "duration": 1.0, "segments": []}

    async def dummy_post(self, url, **kwargs):
        captured_data.update(kwargs.get("data", {}))
        return DummyResponse()

    monkeypatch.setenv("GROQ_API_KEY", "mock-groq-key")
    monkeypatch.setattr("httpx.AsyncClient.post", dummy_post)

    audio = b"RIFF" + b"\x00" * 200
    res = await svc.transcribe_groq(audio, format_hint="wav", prompt="custom test prompt")
    assert captured_data.get("prompt") == "custom test prompt"
    assert str(res) == "hello world"

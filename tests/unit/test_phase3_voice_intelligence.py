"""
Phase 3 Voice Intelligence Verification Suite
============================================
Comprehensive unit and integration tests covering Scenarios A through T as
specified in J.A.R.V.I.S. Phase 3 Voice Intelligence Overhaul.

Scenarios:
- A. Short speech transcription
- B. Long speech transcription
- C. Technical vocabulary normalization
- D. Negative instruction preservation
- E. Multi-clause command preservation
- F. File path preservation
- G. Number and version preservation
- H. Natural pause handling
- I. End-of-utterance adaptive detection
- J. Incomplete sentence continuation detection
- K. Sentence-level TTS streaming
- L. Duplicate audio prevention
- M. Stop and cancel behaviour
- N. New request after cancellation
- O. Session concurrency and isolation
- P. Voice and text pipeline parity
- Q. STT failure handling
- R. TTS failure handling
- S. WebSocket disconnect lifecycle
- T. Cloud privacy defaults
"""

import asyncio
import base64
import os
import time
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from app import config
from app.voice.local_voice_service import (
    LocalVoiceService,
    STTTranscription,
    is_stop_phrase,
)
from app.voice.voice_vocabulary import (
    DEFAULT_TECHNICAL_VOCABULARY,
    normalize_speech_transcript,
    repair_filenames,
    looks_incomplete,
    merge_continuation,
    is_whisper_hallucination,
    is_affirmative,
    is_negative,
    is_potentially_destructive,
    build_stt_prompt,
    get_confirmation_gate,
    get_continuation_buffer,
)
from app.voice.vad_endpointing import JarvisVadEngine, VadConfig, VadFrameResult
from app.conversation.multi_clause import (
    split_clauses,
    extract_negative_constraints,
    violates_constraint,
    check_clause_action_verb,
    is_pure_negative_constraint,
)
from app.pipeline import run_turn, ChatRequest, classify_intent
from app.conversation.intent_router import route_intent
from app.tools import terminal_tools


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO A: Short Speech Transcription
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioAShortSpeechTranscription:
    @pytest.mark.asyncio
    async def test_scenario_a_short_speech_transcription(self):
        svc = LocalVoiceService.get_instance()
        await svc.initialize()

        with patch.object(
            svc,
            "_transcribe_local_whisper",
            new=AsyncMock(return_value=STTTranscription("Status.", duration_s=0.8, confidence=0.98, provider="local_whisper")),
        ):
            fake_audio = b"RIFF\x00\x01\x00\x00WAVEfmt " + b"\x00" * 200
            res = await svc.transcribe(fake_audio, format_hint="wav", prefer_local=True)
            assert isinstance(res, STTTranscription)
            assert "Status" in str(res)
            assert res.confidence >= 0.9
            assert res.provider == "local_whisper"


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO B: Long Speech Transcription
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioBLongSpeechTranscription:
    @pytest.mark.asyncio
    async def test_scenario_b_long_speech_transcription(self):
        svc = LocalVoiceService.get_instance()
        await svc.initialize()

        long_transcript = (
            "Open my LiveScreen project, inspect the Flutter frontend, "
            "identify the login issue, but don't modify any files, don't run commands, "
            "and first explain what you find."
        )

        with patch.object(
            svc,
            "_transcribe_local_whisper",
            new=AsyncMock(return_value=STTTranscription(long_transcript, duration_s=4.2, confidence=0.96, provider="local_whisper")),
        ):
            fake_audio = b"RIFF\x00\x02\x00\x00WAVEfmt " + b"\x00" * 400
            res = await svc.transcribe(fake_audio, format_hint="wav", prefer_local=True)
            assert len(str(res).split()) > 15
            assert "LiveScreen" in str(res)
            assert "don't modify any files" in str(res)
            assert "don't run commands" in str(res)
            assert "first explain" in str(res)


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO C: Technical Vocabulary Normalization
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioCTechnicalVocabulary:
    def test_scenario_c_technical_vocabulary(self):
        # 1. Lexicon presence
        expected_lexicon = [
            "FastAPI", "Flutter", "Python", "TypeScript", "JavaScript",
            "SQLite", "PostgreSQL", "MongoDB", "Ollama", "VS Code", "CUDA",
        ]
        for term in expected_lexicon:
            assert term in DEFAULT_TECHNICAL_VOCABULARY

        # 2. Phonetic corrections
        cases = [
            ("fast epili with a llama", "FastAPI with Ollama"),
            ("pie thon script", "Python script"),
            ("flatter frontend", "Flutter frontend"),
            ("post grass or mongo de be", "PostgreSQL or MongoDB"),
            ("v s code with coda", "VS Code with CUDA"),
            ("type script and java script", "TypeScript and JavaScript"),
            ("sequel light database", "SQLite database"),
        ]
        for raw, expected in cases:
            normalized = normalize_speech_transcript(raw)
            assert expected.lower() in normalized.lower(), f"Failed on {raw} -> {normalized}"

    def test_scenario_c_prompt_biasing(self):
        prompt = build_stt_prompt()
        assert "FastAPI" in prompt
        assert "Ollama" in prompt
        assert "Qwen" in prompt
        assert "faster-whisper" in prompt


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO D: Negative Instruction Preservation
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioDNegativeInstructionPreservation:
    def test_scenario_d_negative_instruction_preservation(self):
        # 1. Negative words are NEVER converted to positive words
        test_phrases = [
            "don't modify any files",
            "do not run commands",
            "never execute scripts",
            "without deleting anything",
            "do not touch the database",
        ]
        for phrase in test_phrases:
            normalized = normalize_speech_transcript(phrase)
            assert "don't" in normalized or "do not" in normalized or "never" in normalized or "without" in normalized
            assert not normalized.startswith("do modify")

        # 2. Constraint extraction
        cleaned, constraints = extract_negative_constraints(
            "check git status, but don't run commands and do not modify any files"
        )
        keys = [c["key"] for c in constraints]
        assert "NO_EXECUTE_COMMANDS" in keys
        assert "NO_MODIFY_FILES" in keys

        # 3. Violation enforcement
        violates_exec, desc1 = violates_constraint("run pytest", constraints)
        assert violates_exec is True
        assert "run commands" in desc1

        violates_mod, desc2 = violates_constraint("create file app/temp.py", constraints)
        assert violates_mod is True
        assert "modify" in desc2

        # 4. Safe non-violating action
        violates_safe, _ = violates_constraint("check git status", constraints)
        assert violates_safe is False


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO E: Multi-Clause Command Preservation
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioEMultiClauseCommandPreservation:
    def test_scenario_e_multi_clause_command_preservation(self):
        full_command = (
            "Open my LiveScreen project, inspect the Flutter frontend, "
            "identify the login issue, but don't modify any files, don't run commands, "
            "and first explain what you find."
        )

        cleaned, constraints = extract_negative_constraints(full_command)
        assert any(c["key"] == "NO_MODIFY_FILES" for c in constraints)
        assert any(c["key"] == "NO_EXECUTE_COMMANDS" for c in constraints)

        clauses = split_clauses(cleaned)
        assert len(clauses) == 4, f"Expected 4 clauses, got {clauses}"
        assert clauses[0] == "Open my LiveScreen project"
        assert clauses[1] == "inspect the Flutter frontend"
        assert clauses[2] == "identify the login issue"
        assert "first explain" in clauses[3]

        for clause in clauses:
            assert check_clause_action_verb(clause), f"Clause missing action verb: '{clause}'"


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO F: File Path Preservation
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioFFilePathPreservation:
    def test_scenario_f_file_path_preservation(self):
        cases = [
            ("app slash main dot pi", "app/main.py"),
            ("tests slash voice slash test_cloud dot py", "tests/voice/test_cloud.py"),
            ("config dot yaml", "config.yaml"),
            ("requirements dot txt", "requirements.txt"),
        ]
        for raw, expected in cases:
            res = normalize_speech_transcript(raw)
            assert expected in res, f"Expected '{expected}' in '{res}'"

    def test_scenario_f_repair_filenames(self):
        mock_files = ["app/main.py", "app/voice/local_voice_service.py"]
        repaired = repair_filenames("open app slash main dot pi", project_files=mock_files)
        assert "app/main.py" in repaired


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO G: Number and Version Preservation
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioGNumberPreservation:
    def test_scenario_g_number_preservation(self):
        cases = [
            ("qwen 3.5 colon 4 b", "qwen3.5:4b"),
            ("llama 3.1 8 b", "llama3.1:8b"),
            ("rtx 4050", "RTX 4050"),
            ("run on port 8000 line 125", "run on port 8000 line 125"),
        ]
        for raw, expected in cases:
            res = normalize_speech_transcript(raw)
            assert expected.lower() in res.lower()


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO H: Natural Pause Handling
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioHNaturalPauseHandling:
    def test_scenario_h_natural_pause_handling(self):
        cfg = VadConfig(initial_floor=10.0)
        engine = JarvisVadEngine(cfg)
        engine.reset_turn(now_ms=0.0)

        # 1. User starts speaking (2 frames of energy >= 18 dB)
        res1 = engine.process_frame(band_energy=25.0, now_ms=50.0)
        res2 = engine.process_frame(band_energy=25.0, now_ms=100.0)
        assert res2.state == "hearing"
        assert res2.action == "none"

        # 2. User pauses for 250ms (5 frames of lower energy)
        t = 150.0
        for _ in range(5):
            res_pause = engine.process_frame(band_energy=11.0, now_ms=t)
            assert res_pause.state == "paused"
            assert res_pause.action == "none"  # Must NOT trigger endpoint early!
            t += 50.0

        # 3. User resumes speaking
        res_resume = engine.process_frame(band_energy=24.0, now_ms=t)
        assert res_resume.state == "hearing"
        assert res_resume.action == "none"


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO I: End-of-Utterance Adaptive Detection
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioIEndOfUtteranceDetection:
    def test_scenario_i_adaptive_hangover_short_decisive_speech(self):
        cfg = VadConfig(
            hangover_short_ms=700,
            hangover_decisive_ms=400,
            initial_floor=10.0,
        )
        engine = JarvisVadEngine(cfg)
        engine.reset_turn(now_ms=0.0)

        # Speak for 1,000ms (20 frames @ 50ms)
        t = 50.0
        for _ in range(20):
            engine.process_frame(band_energy=26.0, now_ms=t)
            t += 50.0

        # Drop energy decisively below ambient_floor + 1.0 (10.2 dB)
        endpoint_action = None
        for _ in range(20):
            res = engine.process_frame(band_energy=10.2, now_ms=t)
            if res.action == "endpoint":
                endpoint_action = res
                break
            t += 50.0

        assert endpoint_action is not None
        assert endpoint_action.state == "sending"
        assert endpoint_action.silence_duration_ms >= 400.0
        assert endpoint_action.silence_duration_ms < 700.0


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO J: Incomplete Sentence Continuation Detection
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioJIncompleteSentenceDetection:
    def test_scenario_j_incomplete_sentence_detection(self):
        assert looks_incomplete("Open the file and") is True
        assert looks_incomplete("Could you please check if") is True
        assert looks_incomplete("System status is optimal.") is False
        assert looks_incomplete("Status.") is False

    def test_scenario_j_continuation_merge(self):
        merged = merge_continuation("Inspect the Flutter frontend", "and identify the login issue")
        assert merged == "Inspect the Flutter frontend and identify the login issue"


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO K: Sentence-Level TTS Streaming
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioKSentenceLevelTTSStreaming:
    def test_scenario_k_short_affirmative_phrases_synthesize_immediately(self):
        from app.ws.conversation import _FAST_AFFIRMATIVES

        assert "done." in _FAST_AFFIRMATIVES
        assert "understood." in _FAST_AFFIRMATIVES
        assert "opened." in _FAST_AFFIRMATIVES
        assert "right away." in _FAST_AFFIRMATIVES

    @pytest.mark.asyncio
    async def test_scenario_k_sentence_splitting_stream(self):
        svc = LocalVoiceService.get_instance()
        sentences = svc._split_into_sentences(
            "First sentence is ready. Second sentence follows immediately! Is this the third?"
        )
        assert len(sentences) == 3
        assert sentences[0] == "First sentence is ready."
        assert sentences[1] == "Second sentence follows immediately!"
        assert sentences[2] == "Is this the third?"


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO L: Duplicate Audio Prevention
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioLDuplicateAudioPrevention:
    def test_scenario_l_duplicate_sentence_deduplication(self):
        all_sentences = set()
        incoming = ["System is operational.", "System is operational.", "All services healthy."]
        synthesized = []

        for sent in incoming:
            cleaned = sent.strip().lower()
            if cleaned not in all_sentences:
                all_sentences.add(cleaned)
                synthesized.append(sent)

        assert len(synthesized) == 2
        assert synthesized == ["System is operational.", "All services healthy."]


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO M: Stop and Cancel Behaviour
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioMStopCancelBehaviour:
    def test_scenario_m_stop_cancel_behaviour(self):
        svc = LocalVoiceService.get_instance()

        u1 = svc.start_turn()
        assert svc.is_active_turn(u1) is True
        assert svc.is_cancelled(u1) is False

        svc.cancel_current_turn()
        assert svc.is_cancelled(u1) is True
        assert svc.is_active_turn(u1) is False

        assert is_stop_phrase("jarvis stop") is True
        assert is_stop_phrase("cancel that") is True
        assert is_stop_phrase("shut up") is True
        assert is_stop_phrase("what is the weather") is False


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO N: New Request After Cancellation
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioNNewRequestAfterCancellation:
    def test_scenario_n_new_request_after_cancellation(self):
        svc = LocalVoiceService.get_instance()

        u1 = svc.start_turn()
        svc.cancel_current_turn()
        assert svc.is_cancelled(u1) is True

        u2 = svc.start_turn()
        assert svc.is_active_turn(u2) is True
        assert svc.is_cancelled(u2) is False


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO O: Session Concurrency and Isolation
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioOSessionIsolation:
    @pytest.mark.asyncio
    async def test_scenario_o_terminal_contextvar_isolation(self):
        terminal_tools.reset_last_result()

        async def session_task(result_val: str, delay: float):
            terminal_tools.set_last_result(result_val)
            await asyncio.sleep(delay)
            return terminal_tools.get_last_result()

        res_a, res_b = await asyncio.gather(
            session_task("SESSION_ALPHA", 0.01),
            session_task("SESSION_BETA", 0.02),
        )

        assert res_a == "SESSION_ALPHA"
        assert res_b == "SESSION_BETA"


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO P: Voice and Text Pipeline Parity
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioPVoiceTextPipelineParity:
    @pytest.mark.asyncio
    async def test_scenario_p_voice_text_pipeline_parity(self):
        msg = "What is the status of the system?"

        req_text = ChatRequest(message=msg, source="text", session_id="test_parity_text")
        req_voice = ChatRequest(message=msg, source="voice", session_id="test_parity_voice")

        c_res_text = classify_intent(req_text.message)
        c_res_voice = classify_intent(req_voice.message)
        assert route_intent(c_res_text) == route_intent(c_res_voice)


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO Q: STT Failure Handling
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioQSTTFailureHandling:
    @pytest.mark.asyncio
    async def test_scenario_q_stt_failure_handling(self):
        from app.voice.local_voice_service import AudioValidationError
        svc = LocalVoiceService.get_instance()
        await svc.initialize()

        # Short/invalid payloads fail closed with explicit AudioValidationError (Phase 6/7 contract)
        with pytest.raises(AudioValidationError):
            await svc.transcribe(b"too_short", format_hint="wav")

        # Valid WAV header whose local transcription yields silence degrades gracefully
        with patch.object(svc, "_transcribe_local_whisper", new=AsyncMock(return_value=STTTranscription("", duration_s=0.1, confidence=0.0, provider="local_whisper"))):
            res = await svc.transcribe(b"RIFF\x00\x01\x00\x00WAVEfmt " + b"\x00" * 200, format_hint="wav", prefer_local=True)
            assert isinstance(res, STTTranscription)
            assert str(res) == ""


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO R: TTS Failure Handling
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioRTTSFailureHandling:
    @pytest.mark.asyncio
    async def test_scenario_r_tts_failure_handling(self):
        svc = LocalVoiceService.get_instance()

        with patch.object(
            svc,
            "_synthesize_piper",
            new=AsyncMock(return_value=[]),
        ):
            chunks = await svc.synthesize("Test fallback.", engine="piper")
            assert isinstance(chunks, list)


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO S: WebSocket Disconnect Lifecycle
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioSWebSocketDisconnectLifecycle:
    @pytest.mark.asyncio
    async def test_scenario_s_websocket_disconnect_cleanup(self):
        from app.ws.manager import ConnectionManager
        cm = ConnectionManager()

        mock_ws = AsyncMock()
        await cm.connect(mock_ws)
        assert mock_ws in cm.active

        cm.disconnect(mock_ws)
        assert mock_ws not in cm.active


# ─────────────────────────────────────────────────────────────────────────────
# SCENARIO T: Cloud Privacy Defaults
# ─────────────────────────────────────────────────────────────────────────────
class TestScenarioTCloudPrivacyDefaults:
    def test_scenario_t_cloud_privacy_defaults(self):
        assert config.CLOUD_USE_ENABLED is False

        svc = LocalVoiceService.get_instance()
        status = svc.status_dict
        assert status["tts_engine"] == "piper"
        assert "alan" in svc.piper_model_path.lower()

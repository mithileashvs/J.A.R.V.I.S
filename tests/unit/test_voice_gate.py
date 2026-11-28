import pytest
from app.voice.voice_vocabulary import (
    looks_incomplete,
    is_whisper_hallucination,
    is_low_confidence_utterance,
    is_potentially_destructive,
)
from app.voice.local_voice_service import is_stop_phrase
from app.pipeline import run_turn, ChatRequest, VoiceTurnState


def test_whisper_hallucination_does_not_drop_pleasantries():
    """Verify 'Thank you.' and 'Bye.' are never dropped as hallucinations."""
    assert not is_whisper_hallucination("Thank you.")
    assert not is_whisper_hallucination("thank you")
    assert not is_whisper_hallucination("Thanks.")
    assert not is_whisper_hallucination("Bye.")
    assert not is_whisper_hallucination("bye")
    assert not is_whisper_hallucination("Goodbye.")

    # Real YouTube subtitle hallucinations are still dropped
    assert is_whisper_hallucination("Thank you for watching.")
    assert is_whisper_hallucination("Thanks for watching!")
    assert is_whisper_hallucination("Subtitles by...")
    assert is_whisper_hallucination("amara.org")


def test_looks_incomplete_detects_dangling_endings():
    """Verify dangling connectors and phrases are detected as incomplete."""
    assert looks_incomplete("commit the changes with message")
    assert looks_incomplete("remind me to call mom at")
    assert looks_incomplete("run the tests and if they fail")
    assert looks_incomplete("check the server and")

    # Complete phrases must not be flagged
    assert not looks_incomplete("Why do we have daylight saving time?")
    assert not looks_incomplete("Commit the fix with an appropriate message")
    assert not looks_incomplete("Cancel that")
    assert not looks_incomplete("Do that")


def test_is_stop_phrase_detects_voice_interruptions():
    """Verify stop phrases are identified for immediate halt."""
    assert is_stop_phrase("stop speaking")
    assert is_stop_phrase("be quiet")
    assert is_stop_phrase("stop")
    assert is_stop_phrase("cancel that")
    assert is_stop_phrase("shut up")
    assert not is_stop_phrase("what is the weather today")


def test_is_potentially_destructive_flags_dangerous_commands():
    """Verify destructive commands require confirmation gating."""
    assert is_potentially_destructive("delete the project folder", "FILE_OPERATION")
    assert is_potentially_destructive("remove all test files", "FILE_OPERATION")
    assert is_potentially_destructive("rm -rf /", "TERMINAL")
    assert not is_potentially_destructive("what is on my screen", "GENERAL_CHAT")


@pytest.mark.asyncio
async def test_voice_gate_in_run_turn():
    """Verify run_turn routes voice-specific validation to appropriate responses."""
    # 1. Dangling ending prompts continuation
    res_dangling = await run_turn(
        ChatRequest(message="commit the changes with message"),
        source="voice",
    )
    assert res_dangling.response in ("I'm listening — please go on.", "Go ahead, I'm listening.")

    # 2. Stop phrase halts immediately
    res_stop = await run_turn(
        ChatRequest(message="stop speaking"),
        source="voice",
    )
    assert res_stop.response in ("Nothing was running.", "Standing down.", "Cancelled.", "Action cancelled.")

    # 3. Low confidence mumble requests repeat
    res_mumble = await run_turn(
        ChatRequest(message="um uh ah"),
        source="voice",
    )
    assert res_mumble.response in ("Didn't catch that. Say again?", "I missed that — say that again?")

    # 4. Destructive command prompts read-back confirmation
    res_destruct = await run_turn(
        ChatRequest(message="delete the project folder"),
        source="voice",
    )
    assert "I heard: 'delete the project folder'. Do that?" in res_destruct.response or "Should I proceed?" in res_destruct.response
    assert res_destruct.requires_confirmation is True

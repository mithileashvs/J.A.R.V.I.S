"""Tests for server-side continuation buffer, whisper hallucination rejection,
and execution confirmation gate.
"""

import pytest
import asyncio
from app.conversation.intent_router import Intent
from app.voice.voice_vocabulary import (
    looks_incomplete,
    merge_continuation,
    is_whisper_hallucination,
    is_affirmative,
    is_negative,
    is_potentially_destructive,
    VoiceConfirmationGate,
    VoiceContinuationBuffer,
)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("open vs code", False),
        ("what is python", False),
        ("show git status", False),
        ("run pytest -q", False),
        ("explain recursion in python", False),
        ("run the tests and", True),
        ("open the file without", True),
        ("what is the time because", True),
        ("check status,", True),
        ("run the test-", True),
        ('say "hello', True),  # unclosed quote
        ("run tests as well as", True),
        ("check git instead of", True),
    ],
)
def test_looks_incomplete_table(text, expected):
    assert looks_incomplete(text) is expected


def test_looks_incomplete_truncated_flag():
    assert looks_incomplete("run tests", truncated=True) is True
    assert looks_incomplete("", truncated=True) is True


def test_merge_continuation_overlapping_words():
    # 1 word overlap ("and")
    res1 = merge_continuation("run the tests and", "and check git status")
    assert res1 == "run the tests and check git status"

    # 2 words overlap ("git status")
    res2 = merge_continuation("check the git status", "git status and commit")
    assert res2 == "check the git status and commit"

    # No overlap
    res3 = merge_continuation("open vs code", "then run the tests")
    assert res3 == "open vs code then run the tests"


def test_is_whisper_hallucination():
    # Common silence artifacts
    assert is_whisper_hallucination("Thank you.") is False  # Pleasantry must NOT be dropped as hallucination
    assert is_whisper_hallucination("Bye.") is False  # Pleasantry must NOT be dropped as hallucination
    assert is_whisper_hallucination("Thanks for watching.") is True
    assert is_whisper_hallucination("Subtitles by the Amara.org community") is False
    assert is_whisper_hallucination("Subtitles by...") is True
    assert is_whisper_hallucination("MBC") is True
    assert is_whisper_hallucination("   ") is True
    assert is_whisper_hallucination("...") is True

    # High no_speech_prob
    assert is_whisper_hallucination("anything at all", no_speech_prob=0.85) is True
    assert is_whisper_hallucination("real spoken sentence", no_speech_prob=0.10) is False

    # Legitimate user text containing thanks
    assert is_whisper_hallucination("Thanks for helping, what is the current git status?") is False
    assert is_whisper_hallucination("What time is it right now?") is False


def test_affirmative_and_negative_matching():
    assert is_affirmative("yes") is True
    assert is_affirmative("Yes, proceed.") is True
    assert is_affirmative("yeah do it") is True
    assert is_affirmative("sure") is True
    assert is_affirmative("go ahead") is True

    assert is_negative("no") is True
    assert is_negative("Cancel that.") is True
    assert is_negative("don't do that") is True
    assert is_negative("never mind") is True
    assert is_negative("stop") is True

    # Unrelated command is neither
    assert is_affirmative("run pytest") is False
    assert is_negative("run pytest") is False


def test_potentially_destructive_filtering():
    # General chat and question answering is never destructive
    assert is_potentially_destructive("delete this concept from my mind", "GENERAL_CHAT") is False
    assert is_potentially_destructive("what is rm -rf?", "QUESTION_ANSWER") is False

    # Destructive tool commands
    assert is_potentially_destructive("delete the temp directory", "FILE_OPERATION") is True
    assert is_potentially_destructive("rm -rf node_modules", "TERMINAL") is True
    assert is_potentially_destructive("kill process 1234", "TERMINAL") is True


def test_voice_confirmation_gate_workflow():
    gate = VoiceConfirmationGate(ttl_seconds=10.0)
    session_id = "test-session-1"

    # No pending action initially
    assert gate.get_pending(session_id) is None

    # Register gated tool action
    gate.register(session_id, "delete all temporary files", Intent.FILE_OPERATION)
    pending = gate.get_pending(session_id)
    assert pending is not None
    assert pending.original_text == "delete all temporary files"
    assert pending.intent == Intent.FILE_OPERATION

    # Pop clears and returns
    popped = gate.pop(session_id)
    assert popped is not None
    assert popped.original_text == "delete all temporary files"

    # Second pop is empty
    assert gate.pop(session_id) is None


@pytest.mark.asyncio
async def test_continuation_buffer_storage_and_cancel():
    buffer = VoiceContinuationBuffer(window_seconds=4.0)
    session_id = "sess-cont-1"

    async def dummy_timer():
        await asyncio.sleep(1.0)

    task = asyncio.create_task(dummy_timer())
    buffer.store(session_id, "run the tests and", timer_task=task, clips_count=1)

    pending = buffer.get_pending(session_id)
    assert pending is not None
    assert pending.text == "run the tests and"
    assert pending.clips_count == 1

    # Storing new chunk cancels previous timer
    task2 = asyncio.create_task(dummy_timer())
    buffer.store(session_id, "run the tests and check git status", timer_task=task2, clips_count=2)
    await asyncio.sleep(0.01)
    assert task.cancelled() is True

    popped = buffer.pop(session_id)
    assert popped.clips_count == 2
    assert popped.text == "run the tests and check git status"
    assert buffer.get_pending(session_id) is None
    task2.cancel()

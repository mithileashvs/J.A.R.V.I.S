import pytest
import asyncio
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock

import reminders
import core.session_context as sc
from app.main import app, chat
from app.pipeline import ChatRequest


@pytest.fixture(autouse=True)
def clean_test_reminders():
    import memory
    reminders.init_reminders_db()
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM reminders WHERE session_id LIKE 'test-%'")
    conn.commit()
    conn.close()
    yield
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM reminders WHERE session_id LIKE 'test-%'")
    conn.commit()
    conn.close()


@pytest.mark.asyncio
async def test_two_turn_reminder_time_then_text():
    """DEF-REM-01: 'Remind me in 2 minutes' -> asks text -> 'to focus on studies' -> created."""
    session_id = "test-session-turn1"
    sc.clear_pending_reminder(session_id)

    # Turn 1: Time provided, text missing
    req1 = ChatRequest(message="Remind me in 2 minutes", session_id=session_id)
    resp1 = await chat(req1)
    assert ("What would you like me to remind you about" in resp1.response or "What should I remind you about" in resp1.response)

    # Verify pending slot exists
    pending = sc.get_pending_reminder(session_id)
    assert pending is not None
    assert pending["waiting_for"] == "text"
    assert "due_at" in pending

    # Turn 2: Text provided (even when Ollama would fail or be offline)
    with patch("ollama.chat", side_effect=RuntimeError("Ollama should not be called")):
        req2 = ChatRequest(message="to focus on studies", session_id=session_id)
        resp2 = await chat(req2)

    assert ("focus on studies" in resp2.response.lower() and ("nudge" in resp2.response.lower() or "remind" in resp2.response.lower() or "reminder set" in resp2.response.lower()))
    assert sc.get_pending_reminder(session_id) is None

    # Verify saved in SQLite database
    rems = reminders.get_reminders(limit=10)
    matching = [r for r in rems if r["session_id"] == session_id]
    assert len(matching) == 1
    assert matching[0]["text"] == "focus on studies"


@pytest.mark.asyncio
async def test_two_turn_reminder_text_then_time():
    """DEF-REM-01: 'Remind me to call John' -> asks time -> 'in 30 minutes' -> created."""
    session_id = "test-session-turn2"
    sc.clear_pending_reminder(session_id)

    # Turn 1: Text provided, time missing
    req1 = ChatRequest(message="Remind me to call John", session_id=session_id)
    resp1 = await chat(req1)
    assert "What time should I set that for" in resp1.response

    # Verify pending slot exists
    pending = sc.get_pending_reminder(session_id)
    assert pending is not None
    assert pending["waiting_for"] == "time"
    assert pending["text"] == "call John"

    # Turn 2: Time provided
    with patch("ollama.chat", side_effect=RuntimeError("Ollama should not be called")):
        req2 = ChatRequest(message="in 30 minutes", session_id=session_id)
        resp2 = await chat(req2)

    assert ("call john" in resp2.response.lower() and ("nudge" in resp2.response.lower() or "remind" in resp2.response.lower() or "reminder set" in resp2.response.lower()))
    assert sc.get_pending_reminder(session_id) is None

    # Verify saved in SQLite database
    rems = reminders.get_reminders(limit=10)
    matching = [r for r in rems if r["session_id"] == session_id]
    assert len(matching) == 1
    assert matching[0]["text"] == "call John"


@pytest.mark.asyncio
async def test_pending_reminder_cancellation():
    """Cancellation words ('cancel', 'nevermind', etc.) clear pending reminder."""
    session_id = "test-session-cancel"
    sc.clear_pending_reminder(session_id)

    req1 = ChatRequest(message="Remind me in 5 minutes", session_id=session_id)
    resp1 = await chat(req1)
    assert ("What would you like me to remind you about" in resp1.response or "What should I remind you about" in resp1.response)

    req2 = ChatRequest(message="never mind", session_id=session_id)
    resp2 = await chat(req2)
    assert "Cancelled" in resp2.response
    assert sc.get_pending_reminder(session_id) is None

    # No reminder was saved
    rems = reminders.get_reminders(limit=10)
    matching = [r for r in rems if r["session_id"] == session_id]
    assert len(matching) == 0


@pytest.mark.asyncio
async def test_pending_reminder_session_isolation():
    """Pending reminders in session A do not interfere with session B."""
    sc.clear_pending_reminder("test-session-A")
    sc.clear_pending_reminder("test-session-B")

    await chat(ChatRequest(message="Remind me in 10 minutes", session_id="test-session-A"))
    assert sc.get_pending_reminder("test-session-A") is not None
    assert sc.get_pending_reminder("test-session-B") is None

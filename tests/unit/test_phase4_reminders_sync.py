"""
Unit & Integration Tests for Phase 4 Task 3:
Reminders, Timers, Snooze/Dismiss, Device Arbitration, and Unified Sync Protocol.
"""

from datetime import datetime, timedelta, timezone
import pytest
import pytz
from fastapi.testclient import TestClient

from app.automation import reminders, tasks
from app.core import device_tracker
from app.main import app
from app.pipeline import run_turn, ChatRequest
import memory


@pytest.fixture
def client():
    return TestClient(app)


def test_timer_persistence_and_due_detection():
    """Test timer creation, persistence in SQLite, and due checking."""
    reminders.init_reminders_db()

    # 1. Create a 2-second timer
    timer = reminders.create_timer(duration_seconds=2, label="Egg Timer")
    assert timer["kind"] == "timer"
    assert timer["text"] == "Egg Timer"
    assert timer["status"] == "PENDING"
    timer_id = timer["id"]

    # 2. Immediately: should NOT be due
    now_before = datetime.now(pytz.utc)
    due_now = reminders.get_due_undelivered_reminders(now=now_before)
    assert not any(r["id"] == timer_id for r in due_now)

    # 3. Simulate passage of 3 seconds: should BE due
    now_after = now_before + timedelta(seconds=3)
    due_after = reminders.get_due_undelivered_reminders(now=now_after)
    assert any(r["id"] == timer_id for r in due_after)

    # 4. Mark delivered
    reminders.mark_delivered(timer_id, delivered_by="laptop")
    due_again = reminders.get_due_undelivered_reminders(now=now_after)
    assert not any(r["id"] == timer_id for r in due_again)


def test_snooze_and_dismiss_semantics():
    """Test snooze postpones due time and dismiss permanently suppresses."""
    reminders.init_reminders_db()
    now_utc = datetime.now(pytz.utc)

    # 1. Create reminder due now
    rem = reminders.create_reminder(
        session_id="test",
        text="Review PR",
        due_at=now_utc - timedelta(seconds=10),
    )
    rem_id = rem["id"]

    # Initially due
    assert any(r["id"] == rem_id for r in reminders.get_due_undelivered_reminders(now=now_utc))

    # 2. Snooze for 10 minutes
    snoozed = reminders.snooze(rem_id, minutes=10)
    assert snoozed["snoozed_until"] is not None

    # At +5 minutes: NOT due
    at_5_min = now_utc + timedelta(minutes=5)
    assert not any(r["id"] == rem_id for r in reminders.get_due_undelivered_reminders(now=at_5_min))

    # At +11 minutes: IS due
    at_11_min = now_utc + timedelta(minutes=11)
    assert any(r["id"] == rem_id for r in reminders.get_due_undelivered_reminders(now=at_11_min))

    # 3. Dismiss reminder
    dismissed = reminders.dismiss(rem_id)
    assert dismissed["dismissed_at"] is not None
    assert dismissed["status"] == "DISMISSED"

    # Even at +1 hour: NEVER due
    at_1_hr = now_utc + timedelta(hours=1)
    assert not any(r["id"] == rem_id for r in reminders.get_due_undelivered_reminders(now=at_1_hr))


def test_device_audible_alert_arbitration():
    """Test audible alert arbitration between phone and laptop."""
    now = 1000.0

    # Case 1: Both active in last 60s, phone more recently
    device_tracker._device_activity["laptop"] = now - 30.0
    device_tracker._device_activity["phone"] = now - 5.0
    target = device_tracker.resolve_delivery_target(now_ts=now)
    assert target["audible_device"] == "phone"
    assert "laptop" in target["silent_devices"]

    # Case 2: Both active in last 60s, laptop more recently
    device_tracker._device_activity["laptop"] = now - 5.0
    device_tracker._device_activity["phone"] = now - 25.0
    target = device_tracker.resolve_delivery_target(now_ts=now)
    assert target["audible_device"] == "laptop"
    assert "phone" in target["silent_devices"]

    # Case 3: Only laptop active recently
    device_tracker._device_activity["laptop"] = now - 10.0
    device_tracker._device_activity["phone"] = now - 120.0
    target = device_tracker.resolve_delivery_target(now_ts=now)
    assert target["audible_device"] == "laptop"

    # Case 4: Neither active recently -> defaults to laptop
    device_tracker._device_activity["laptop"] = now - 200.0
    device_tracker._device_activity["phone"] = now - 300.0
    target = device_tracker.resolve_delivery_target(now_ts=now)
    assert target["audible_device"] == "laptop"


def test_sync_changes_cursor_and_tombstones(client):
    """Test GET /api/sync/changes returns incremental updates and tombstones for deleted items."""
    memory.init_db()
    reminders.init_reminders_db()
    tasks.init_tasks_db()

    t0 = "2026-11-03T10:00:00Z"

    # 1. Create a note and task before cursor
    note = memory.create_or_update_note("note_sync_1", "Meeting Notes", "Content here")
    task = tasks.create_task("Fix bug")

    # 2. Get cursor watermark
    res = client.get("/api/sync/changes")
    assert res.status_code == 200
    watermark = res.json()["server_time"]

    # 3. Delete note -> sets tombstone
    memory.delete_note(note["id"])

    # 4. Create new reminder after watermark
    rem = reminders.create_reminder("sync_test", "Call dentist", datetime.now(pytz.utc) + timedelta(hours=2))

    # 5. Query changes since watermark
    res_changes = client.get(f"/api/sync/changes?since={watermark}")
    assert res_changes.status_code == 200
    data = res_changes.json()["changes"]

    # Deleted note must be returned as a tombstone
    deleted_notes = [n for n in data["notes"] if n.get("id") == note["id"]]
    assert len(deleted_notes) == 1
    assert "deleted_at" in deleted_notes[0]

    # New reminder must be returned in full
    rem_changes = [r for r in data["reminders"] if r.get("id") == rem["id"]]
    assert len(rem_changes) == 1
    assert rem_changes[0]["text"] == "Call dentist"


def test_sync_push_conflict_resolution_lww(client):
    """Test POST /api/sync/push LWW conflict resolution."""
    memory.init_db()
    note_id = "test_note_lww"

    # Seed note on server with updated_at = 12:00:00
    conn = memory.get_connection()
    conn.execute("""
        INSERT INTO notes (id, title, content, is_pinned, is_archived, created_at, updated_at, version, origin_device)
        VALUES (?, 'Server Title', 'Server Content', 0, 0, '2026-11-03T11:00:00Z', '2026-11-03T12:00:00Z', 1, 'laptop')
    """, (note_id,))
    conn.commit()
    conn.close()

    # 1. Incoming write with older updated_at (11:30:00) -> ignored
    older_push = {
        "device": "phone",
        "notes": [{
            "id": note_id,
            "title": "Stale Title",
            "content": "Stale Content",
            "updated_at": "2026-11-03T11:30:00Z",
            "version": 2,
        }],
    }
    res_older = client.post("/api/sync/push", json=older_push)
    assert res_older.status_code == 200
    assert res_older.json()["conflicts_ignored"] == 1
    assert res_older.json()["applied"]["notes"] == 0

    # Verify server content remains untouched
    current_note = memory.get_note(note_id)
    assert current_note["title"] == "Server Title"

    # 2. Incoming write with newer updated_at (12:30:00) -> applied
    newer_push = {
        "device": "phone",
        "notes": [{
            "id": note_id,
            "title": "Updated Title",
            "content": "Updated Content",
            "updated_at": "2026-11-03T12:30:00Z",
            "version": 3,
        }],
    }
    res_newer = client.post("/api/sync/push", json=newer_push)
    assert res_newer.status_code == 200
    assert res_newer.json()["applied"]["notes"] == 1

    # Verify server content was updated
    updated_note = memory.get_note(note_id)
    assert updated_note["title"] == "Updated Title"
    assert updated_note["content"] == "Updated Content"


@pytest.mark.asyncio
async def test_conversational_timer_and_snooze():
    """Test conversational chat commands for timers and snooze."""
    session_id = f"test_chat_timers_{int(datetime.now().timestamp() * 1000)}"

    # 1. Create a timer via chat
    req1 = ChatRequest(message="set a timer for 10 minutes", session_id=session_id)
    res1 = await run_turn(req1)
    assert "Timer set for 10" in res1.response or "Timer" in res1.response

    # 2. Cancel timer via chat
    req2 = ChatRequest(message="cancel timer", session_id=session_id)
    res2 = await run_turn(req2)
    assert "Cancelled timer" in res2.response

    # 3. Snooze via chat
    rem = reminders.create_reminder(session_id, "Take medication", datetime.now(pytz.utc))
    req3 = ChatRequest(message="snooze for 15 minutes", session_id=session_id)
    res3 = await run_turn(req3)
    assert "Snoozed" in res3.response
    assert "15 minutes" in res3.response

    # 4. Dismiss via chat
    req4 = ChatRequest(message="dismiss that", session_id=session_id)
    res4 = await run_turn(req4)
    assert "Dismissed" in res4.response

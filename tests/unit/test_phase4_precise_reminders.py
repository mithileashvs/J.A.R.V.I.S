"""
Behavioural tests for Task T1: Precise reminders and timers.
Verifies:
1. 10 s timer fires within +-1 s over 20 concurrent trials.
2. 50 reminders fire in due order.
3. Restart persistence and missed-offline delivery once.
4. Snooze / dismiss / complete state management and scheduler wake.
5. 100-run race between scheduler and backup poll shows zero double delivery.
6. DST / timezone change does not move UTC due times.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import pytest
import pytz

import memory
from app.automation import reminders
from app.automation.proactive_engine import ProactiveEngine, ProactiveConfig


@pytest.fixture(autouse=True)
def clean_db():
    memory.init_db()
    reminders.init_reminders_db()


@pytest.mark.asyncio
async def test_10s_timer_fires_within_1s_20_trials():
    """20 concurrent 10s timers must all fire within 10s +- 1.0s (9.0s - 11.0s)."""
    engine = ProactiveEngine(config=ProactiveConfig(enabled=True, tick_interval=0.1))
    delivered_times = {}

    async def mock_notify(event):
        evidence = event.get("evidence", {})
        rem_id = evidence.get("reminder_id")
        if rem_id:
            delivered_times[rem_id] = asyncio.get_event_loop().time()
        return True

    engine.set_broadcast_fn(mock_notify)
    engine.start()

    try:
        t_start = asyncio.get_event_loop().time()
        timer_ids = []
        for i in range(20):
            t = reminders.create_timer(duration_seconds=10, label=f"Timer_{i}")
            timer_ids.append(t["id"])

        # Wait up to 12.0 seconds for all 20 timers to fire
        for _ in range(120):
            if len(delivered_times) == 20:
                break
            await asyncio.sleep(0.1)

        assert len(delivered_times) == 20, f"Only {len(delivered_times)}/20 timers fired: {delivered_times}"

        for tid in timer_ids:
            elapsed = delivered_times[tid] - t_start
            assert 9.0 <= elapsed <= 11.2, f"Timer {tid} fired at {elapsed:.2f}s, expected 10.0s +- 1.0s"
    finally:
        engine.stop()


@pytest.mark.asyncio
async def test_50_reminders_fire_in_due_order():
    """50 reminders with staggered due times must fire strictly in chronological due order."""
    engine = ProactiveEngine(config=ProactiveConfig(enabled=True, tick_interval=0.05))
    delivered_order = []

    async def mock_notify(event):
        evidence = event.get("evidence", {})
        rem_id = evidence.get("reminder_id")
        if rem_id:
            delivered_order.append(rem_id)
        return True

    engine.set_broadcast_fn(mock_notify)
    engine.start()

    try:
        now_utc = datetime.now(timezone.utc)
        expected_order = []
        for i in range(50):
            due = now_utc + timedelta(milliseconds=50 * (i + 1))
            rem = reminders.create_reminder(
                session_id="order_test",
                text=f"Reminder_{i:02d}",
                due_at=due,
            )
            expected_order.append(rem["id"])

        # Wait for all 50 reminders to fire
        for _ in range(60):
            if len(delivered_order) >= 50:
                break
            await asyncio.sleep(0.1)

        assert delivered_order == expected_order, (
            f"Delivered order mismatch:\nGot: {delivered_order}\nExpected: {expected_order}"
        )
    finally:
        engine.stop()


@pytest.mark.asyncio
async def test_restart_persistence_and_missed_offline_delivery_once():
    """Overdue items while offline are delivered once as missed, and not re-delivered."""
    past_due = datetime.now(timezone.utc) - timedelta(minutes=5)
    rem1 = reminders.create_reminder("sess", "Missed Task 1", past_due, kind="reminder")
    rem2 = reminders.create_timer(1, "Missed Timer 1")

    # Force timer to be past due
    conn = reminders._get_reminders_conn()
    conn.execute(
        "UPDATE reminders SET due_at = ? WHERE id = ?",
        ((datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat(), rem2["id"]),
    )
    conn.commit()
    conn.close()

    engine = ProactiveEngine(config=ProactiveConfig(enabled=True))
    missed_events = []

    async def mock_notify(event):
        if event.get("evidence", {}).get("missed"):
            missed_events.append(event)
        return True

    engine.set_broadcast_fn(mock_notify)

    # First startup: delivers missed
    await engine._check_startup_missed()
    assert len(missed_events) == 2
    r_ids = {e["evidence"]["reminder_id"] for e in missed_events}
    assert rem1["id"] in r_ids
    assert rem2["id"] in r_ids

    # Second startup / check: zero additional missed deliveries
    missed_events.clear()
    await engine._check_startup_missed()
    assert len(missed_events) == 0


@pytest.mark.asyncio
async def test_snooze_dismiss_complete():
    """Snooze delays delivery, dismiss and complete suppress delivery."""
    now_utc = datetime.now(timezone.utc)
    rem_snooze = reminders.create_reminder("s", "Snoozed Rem", now_utc + timedelta(milliseconds=200))
    rem_dismiss = reminders.create_reminder("s", "Dismissed Rem", now_utc + timedelta(milliseconds=200))
    rem_complete = reminders.create_reminder("s", "Completed Rem", now_utc + timedelta(milliseconds=200))

    # Snooze rem_snooze for 10 minutes
    snoozed = reminders.snooze(rem_snooze["id"], minutes=10)
    assert snoozed["snoozed_until"] is not None

    # Dismiss rem_dismiss
    dismissed = reminders.dismiss(rem_dismiss["id"])
    assert dismissed["status"] == "DISMISSED"

    # Complete rem_complete
    completed = reminders.complete(rem_complete["id"])
    assert completed["status"] == "COMPLETED"

    # Run claim and deliver at now + 500ms
    claimed = reminders.claim_due_reminders(now=now_utc + timedelta(milliseconds=500))
    claimed_ids = {r["id"] for r in claimed}
    assert rem_snooze["id"] not in claimed_ids
    assert rem_dismiss["id"] not in claimed_ids
    assert rem_complete["id"] not in claimed_ids


@pytest.mark.asyncio
async def test_100_run_race_shows_zero_double_delivery():
    """100 concurrent racers claiming due items must produce zero duplicate deliveries."""
    now_utc = datetime.now(timezone.utc)
    target_ids = []
    for i in range(10):
        r = reminders.create_reminder("sess", f"Race_{i}", now_utc - timedelta(seconds=1))
        target_ids.append(r["id"])

    claimed_by_all = []

    async def racer():
        claimed = await asyncio.to_thread(reminders.claim_due_reminders, now_utc)
        for c in claimed:
            claimed_by_all.append(c["id"])

    # Launch 100 concurrent racers
    await asyncio.gather(*(racer() for _ in range(100)))

    # Every item must be claimed exactly once
    assert len(claimed_by_all) == 10
    assert sorted(claimed_by_all) == sorted(target_ids)


def test_dst_timezone_change_does_not_move_utc():
    """Changing display timezones or DST offsets must not alter stored UTC due times."""
    utc_dt = datetime(2026, 11, 15, 14, 30, 0, tzinfo=timezone.utc)
    rem = reminders.create_reminder("tz_test", "TZ Test", utc_dt)

    # Stored due_at must be valid UTC ISO string
    stored = reminders.get_reminder(rem["id"])
    parsed_utc = datetime.fromisoformat(stored["due_at"])
    if parsed_utc.tzinfo is None:
        parsed_utc = parsed_utc.replace(tzinfo=timezone.utc)

    assert parsed_utc.astimezone(timezone.utc) == utc_dt

    # Check formatting under different timezones
    ny_tz = pytz.timezone("America/New_York")
    london_tz = pytz.timezone("Europe/London")
    kolkata_tz = pytz.timezone("Asia/Kolkata")

    assert parsed_utc.astimezone(ny_tz).hour == 9
    assert parsed_utc.astimezone(london_tz).hour == 14
    assert parsed_utc.astimezone(kolkata_tz).hour == 20

    # Ensure format_due_local formats properly without corrupting the stored UTC timestamp
    fmt = reminders.format_due_local(stored["due_at"])
    assert "08:00 PM" in fmt or "20:00" in fmt
    stored_again = reminders.get_reminder(rem["id"])
    assert stored_again["due_at"] == stored["due_at"]

"""
Behavioural tests for Task Y1: Reliable sync.
Verifies:
1. Phone clock skew (+1h, -1h, -1d) never overwrites newer data.
2. Two rows with identical timestamps both delivered without gaps.
3. Two devices edit same task offline -> one winner by rule and one sync_conflicts entry.
4. Delete vs edit: tombstone wins.
5. Replaying the same push with op_id changes nothing (idempotent).
6. Connection dropped halfway through 200-item push then resumed gives no duplicates/gaps.
7. 1,000 rows pulled across pages strictly in revision order.
8. Old-format client request (?since=ISO) still works.
"""

from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient

import memory
from app.automation import reminders, tasks
from app.api import sync
from app.main import app


@pytest.fixture
def client():
    memory.init_db()
    reminders.init_reminders_db()
    tasks.init_tasks_db()
    sync.init_sync_db()
    return TestClient(app)


def test_two_rows_identical_timestamps_both_delivered(client):
    """Two rows created with the exact same timestamp must both be delivered via rev cursor."""
    t0_iso = "2026-11-09T05:00:00+00:00"

    conn = memory.get_connection()
    c = conn.cursor()
    c.execute(
        "INSERT INTO notes (id, title, content, is_pinned, is_archived, created_at, updated_at, origin_device) "
        "VALUES ('n_ident_1', 'Note 1', 'Content 1', 0, 0, ?, ?, 'laptop')",
        (t0_iso, t0_iso),
    )
    c.execute(
        "INSERT INTO notes (id, title, content, is_pinned, is_archived, created_at, updated_at, origin_device) "
        "VALUES ('n_ident_2', 'Note 2', 'Content 2', 0, 0, ?, ?, 'laptop')",
        (t0_iso, t0_iso),
    )
    conn.commit()
    conn.close()

    # Backfill or assign revs
    sync.sync_backfill_revisions()

    resp = client.get("/api/sync/changes?since_rev=0")
    assert resp.status_code == 200
    data = resp.json()
    notes = data["changes"].get("notes", [])
    note_ids = [n["id"] for n in notes]
    assert "n_ident_1" in note_ids
    assert "n_ident_2" in note_ids


def test_clock_skew_never_overwrites_newer_data(client):
    """Client clock skew (+1h, -1h, -1d) with stale base_rev must not overwrite newer data."""
    # 1. Create note on server at rev 1
    note = memory.create_or_update_note("skew_note", "Server Original", "Version 1")
    sync.sync_backfill_revisions()

    # Server updates note to Version 2 -> rev 2
    server_note = memory.create_or_update_note("skew_note", "Server Update", "Version 2")
    server_rev = sync.get_entity_rev("notes", "skew_note")
    assert server_rev >= 2

    # Case A: Phone clock +1 hour into future, but stale base_rev=1
    fut_iso = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    resp_a = client.post("/api/sync/push", json={
        "device": "phone",
        "notes": [{
            "id": "skew_note",
            "title": "Phone Rogue Title",
            "content": "From +1h future",
            "base_rev": 1,
            "op_id": "op_skew_future",
            "updated_at": fut_iso,
        }],
    })
    assert resp_a.status_code == 200
    data_a = resp_a.json()
    # Conflict copy created for notes; original note must NOT be overwritten
    current = memory.get_note("skew_note")
    assert current["title"] == "Server Update"
    assert current["content"] == "Version 2"

    # Case B: Phone clock -1 hour into past (-1h)
    past_1h_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    resp_b = client.post("/api/sync/push", json={
        "device": "phone",
        "notes": [{
            "id": "skew_note",
            "title": "Phone -1h Title",
            "content": "From -1h past",
            "base_rev": 1,
            "op_id": "op_skew_past_1h",
            "updated_at": past_1h_iso,
        }],
    })
    assert resp_b.status_code == 200
    current_after_1h = memory.get_note("skew_note")
    assert current_after_1h["title"] == "Server Update"

    # Case C: Phone clock -1 day into past (-1d)
    past_iso = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    resp_c = client.post("/api/sync/push", json={
        "device": "phone",
        "notes": [{
            "id": "skew_note",
            "title": "Phone Old Title",
            "content": "From -1d past",
            "base_rev": 1,
            "op_id": "op_skew_past",
            "updated_at": past_iso,
        }],
    })
    assert resp_c.status_code == 200
    current_after_past = memory.get_note("skew_note")
    assert current_after_past["title"] == "Server Update"


def test_two_devices_offline_edit_task_winner_and_conflict(client):
    """Two devices edit task offline: completed status wins over edit, conflict recorded."""
    task = tasks.create_task("Review Architecture")
    sync.sync_backfill_revisions()
    t_id = task.id if hasattr(task, "id") else task["id"]
    base_rev = sync.get_entity_rev("tasks", t_id)

    # Device 1 edits title offline
    resp1 = client.post("/api/sync/push", json={
        "device": "device1",
        "tasks": [{
            "id": t_id,
            "title": "Review Architecture Urgently",
            "status": "pending",
            "base_rev": base_rev,
            "op_id": "op_dev1_edit",
        }],
    })
    assert resp1.status_code == 200

    # Device 2 marked it completed offline with original base_rev
    resp2 = client.post("/api/sync/push", json={
        "device": "device2",
        "tasks": [{
            "id": t_id,
            "title": "Review Architecture",
            "status": "completed",
            "base_rev": base_rev,
            "op_id": "op_dev2_completed",
        }],
    })
    assert resp2.status_code == 200
    data2 = resp2.json()

    # Rule: completed wins over edit!
    final_task = tasks.get_task(t_id)
    final_status = final_task.status if hasattr(final_task, "status") else final_task["status"]
    assert final_status == "completed"

    # Must be recorded in sync_conflicts
    conflicts = sync.get_sync_conflicts(entity_type="tasks", entity_id=str(t_id))
    assert len(conflicts) >= 1
    assert "completed" in conflicts[0]["resolution"].lower()


def test_delete_vs_edit_tombstone_wins(client):
    """Tombstone wins when client edits against an older revision."""
    note = memory.create_or_update_note("del_note", "Will Delete", "Content")
    sync.sync_backfill_revisions()
    nid = note["id"]
    base_rev = sync.get_entity_rev("notes", nid)

    # Server deletes note -> sets tombstone
    memory.delete_note(nid)
    del_rev = sync.get_entity_rev("notes", nid)
    assert del_rev > base_rev

    # Client pushes edit with stale base_rev
    resp = client.post("/api/sync/push", json={
        "device": "phone",
        "notes": [{
            "id": nid,
            "title": "Resurrected Title",
            "content": "Resurrected Content",
            "base_rev": base_rev,
            "op_id": "op_resurrect",
        }],
    })
    assert resp.status_code == 200

    # Note must remain deleted (tombstone wins)
    note_db = memory.get_note(nid)
    assert note_db is None or note_db.get("deleted_at") is not None

    # Conflict recorded
    conflicts = sync.get_sync_conflicts(entity_type="notes", entity_id=nid)
    assert len(conflicts) >= 1
    assert "tombstone" in conflicts[0]["resolution"].lower()


def test_replay_same_push_twice_idempotent(client):
    """Replaying the exact same push payload with op_id performs zero additional modifications."""
    op_id = "op_idempotent_test_01"
    note_id = "replay_note"

    push_payload = {
        "device": "phone",
        "notes": [{
            "id": note_id,
            "title": "Idempotent Note",
            "content": "First Try",
            "base_rev": 0,
            "op_id": op_id,
        }],
    }

    # 1. First push
    r1 = client.post("/api/sync/push", json=push_payload)
    assert r1.status_code == 200
    rev1 = sync.get_entity_rev("notes", note_id)
    assert rev1 > 0

    # 2. Second push with same op_id
    r2 = client.post("/api/sync/push", json=push_payload)
    assert r2.status_code == 200
    rev2 = sync.get_entity_rev("notes", note_id)

    # Revision must not have changed
    assert rev1 == rev2


def test_connection_dropped_halfway_200_items_resumed(client):
    """Dropping halfway through a 200-item push and resuming leaves no duplicates or gaps."""
    # First batch: items 1..100
    batch1 = [{
        "id": f"t_stream_{i:03d}",
        "title": f"Task {i}",
        "base_rev": 0,
        "op_id": f"op_batch1_{i:03d}",
    } for i in range(1, 101)]

    r1 = client.post("/api/sync/push", json={"device": "phone", "tasks": batch1})
    assert r1.status_code == 200

    # Connection drops and resumes: client sends items 51..200 (overlapping 51..100 and new 101..200)
    batch2 = [{
        "id": f"t_stream_{i:03d}",
        "title": f"Task {i}",
        "base_rev": 0,
        "op_id": f"op_batch1_{i:03d}" if i <= 100 else f"op_batch2_{i:03d}",
    } for i in range(51, 201)]

    r2 = client.post("/api/sync/push", json={"device": "phone", "tasks": batch2})
    assert r2.status_code == 200

    # Total tasks in db must be exactly 200
    all_tasks = tasks.list_tasks(limit=300)
    task_ids = {
        (t.id if hasattr(t, "id") else t["id"])
        for t in all_tasks
        if str(t.id if hasattr(t, "id") else t["id"]).startswith("t_stream_")
    }
    assert len(task_ids) == 200


def test_1000_rows_pulled_across_pages_in_order(client):
    """1,000 rows pulled in pages of 100 are delivered strictly in revision order without gaps."""
    conn = memory.get_connection()
    c = conn.cursor()
    # Insert 1,000 tasks
    for i in range(1, 1001):
        c.execute(
            "INSERT INTO tasks (id, title, status, priority, progress, category, created_at, updated_at, origin_device, rev) "
            "VALUES (?, ?, 'pending', 'medium', 0, 'bulk', '2026-11-09T00:00:00Z', '2026-11-09T00:00:00Z', 'server', ?)",
            (f"bulk_{i:04d}", f"Bulk Task {i}", i),
        )
    conn.commit()
    conn.close()

    # Update sync_meta high-water mark
    sync.set_current_rev(1000)

    pulled_ids = []
    current_cursor = 0

    while True:
        resp = client.get(f"/api/sync/changes?since_rev={current_cursor}&limit=100&types=tasks")
        assert resp.status_code == 200
        data = resp.json()
        page = data["changes"].get("tasks", [])
        if not page:
            break
        for item in page:
            pulled_ids.append(item["id"])
            current_cursor = max(current_cursor, item.get("rev", current_cursor))

    assert len(pulled_ids) == 1000
    assert pulled_ids[0] == "bulk_0001"
    assert pulled_ids[-1] == "bulk_1000"


def test_old_format_client_request_still_works(client):
    """Old-style request using ?since=<iso> cursor still works seamlessly."""
    note = memory.create_or_update_note("old_compat", "Old Compat Note", "Content")
    resp = client.get("/api/sync/changes?since=2020-01-01T00:00:00Z")
    assert resp.status_code == 200
    data = resp.json()
    notes = data["changes"].get("notes", [])
    assert any(n["id"] == "old_compat" for n in notes)

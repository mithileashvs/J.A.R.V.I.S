"""
Test Suite for J.A.R.V.I.S. Notes Synchronization & Database Persistence.
Verifies Phase 2 (DEF-03) requirements:
- Persistent SQLite notes table and index creation in memory.py.
- Authenticated CRUD REST endpoints in main.py (/api/notes, /notes, /api/notes/sync).
- Conflict handling (last-write-wins) and duplicate prevention.
- Security enforcement (rejection of bad tokens with 401, query credentials with 400).
- Preservation of other database tables (sessions, conversations, meta).
"""
import pytest
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient
import main
import memory
from config import API_KEY

client = TestClient(main.app)
AUTH_HEADERS = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}


class TestNotesDatabaseStorage:
    def setup_method(self):
        memory.init_db()

    def test_notes_table_initialized_and_accessible(self):
        conn = memory.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='notes'")
        row = cursor.fetchone()
        conn.close()
        assert row is not None, "notes table was not created in sqlite schema"

    def test_create_and_read_note(self):
        note_id = "test_db_note_1"
        created = memory.create_or_update_note(
            note_id=note_id,
            title="Database Test",
            content="Persistent content",
            is_pinned=True,
            is_archived=False,
        )
        assert created["id"] == note_id
        assert created["title"] == "Database Test"
        assert created["is_pinned"] is True

        retrieved = memory.get_note(note_id)
        assert retrieved is not None
        assert retrieved["title"] == "Database Test"
        assert retrieved["content"] == "Persistent content"

        # Cleanup
        memory.delete_note(note_id)
        assert memory.get_note(note_id) is None

    def test_conflict_handling_last_write_wins(self):
        note_id = "conflict_note_test"
        t1 = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        t2 = datetime.now(timezone.utc).isoformat()

        # Insert older version
        memory.create_or_update_note(
            note_id=note_id,
            title="Version 1",
            content="Old Content",
            updated_at=t1,
        )

        # Update with newer version -> should update
        memory.create_or_update_note(
            note_id=note_id,
            title="Version 2",
            content="Newer Content",
            updated_at=t2,
        )
        n = memory.get_note(note_id)
        assert n["title"] == "Version 2"

        # Attempt to overwrite with older timestamp -> should be ignored by conflict clause
        memory.create_or_update_note(
            note_id=note_id,
            title="Stale Version",
            content="Stale Content",
            updated_at=t1,
        )
        n2 = memory.get_note(note_id)
        assert n2["title"] == "Version 2", "Stale write overwrote newer write!"

        # Cleanup
        memory.delete_note(note_id)

    def test_existing_tables_remain_intact(self):
        conn = memory.get_connection()
        cursor = conn.cursor()
        for tbl in ["conversations", "sessions", "system_events", "meta"]:
            cursor.execute(f"SELECT COUNT(*) as count FROM {tbl}")
            row = cursor.fetchone()
            assert row is not None, f"Existing table {tbl} was damaged"
        conn.close()


class TestNotesRestApiEndpoints:
    def setup_method(self):
        memory.init_db()

    def test_list_notes_empty_or_populated(self):
        r = client.get("/api/notes", headers=AUTH_HEADERS)
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "ok"
        assert isinstance(data["notes"], list)

    def test_create_and_retrieve_note_via_rest(self):
        payload = {
            "title": "REST Test Note",
            "content": "REST content verified",
            "is_pinned": True,
        }
        r_create = client.post("/api/notes", json=payload, headers=AUTH_HEADERS)
        assert r_create.status_code == 200
        res_data = r_create.json()
        assert res_data["status"] == "ok"
        note = res_data["note"]
        note_id = note["id"]
        assert note["title"] == "REST Test Note"
        assert note["is_pinned"] is True

        # Retrieve
        r_get = client.get(f"/api/notes/{note_id}", headers=AUTH_HEADERS)
        assert r_get.status_code == 200
        assert r_get.json()["note"]["title"] == "REST Test Note"

        # Update
        r_put = client.put(f"/api/notes/{note_id}", json={"title": "Updated REST Title"}, headers=AUTH_HEADERS)
        assert r_put.status_code == 200
        assert r_put.json()["note"]["title"] == "Updated REST Title"

        # Delete
        r_del = client.delete(f"/api/notes/{note_id}", headers=AUTH_HEADERS)
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] is True

        # Verify 404 after deletion
        r_after = client.get(f"/api/notes/{note_id}", headers=AUTH_HEADERS)
        assert r_after.status_code == 404

    def test_batch_sync_endpoint(self):
        batch_payload = {
            "notes": [
                {"id": "batch_note_1", "title": "Batch Note 1", "content": "Body 1", "is_pinned": False},
                {"id": "batch_note_2", "title": "Batch Note 2", "content": "Body 2", "is_pinned": True},
            ]
        }
        r_sync = client.post("/api/notes/sync", json=batch_payload, headers=AUTH_HEADERS)
        assert r_sync.status_code == 200
        data = r_sync.json()
        assert data["status"] == "ok"
        assert data["synced"] == 2

        # Verify both notes can be listed
        r_list = client.get("/api/notes", headers=AUTH_HEADERS)
        notes = r_list.json()["notes"]
        ids = [n["id"] for n in notes]
        assert "batch_note_1" in ids
        assert "batch_note_2" in ids

        # Cleanup
        client.delete("/api/notes/batch_note_1", headers=AUTH_HEADERS)
        client.delete("/api/notes/batch_note_2", headers=AUTH_HEADERS)

    def test_unauthenticated_request_rejected(self):
        bad_headers = {"Authorization": "Bearer bad_secret_key_12345"}
        r = client.get("/api/notes", headers=bad_headers)
        if API_KEY:
            assert r.status_code == 401
            assert "Unauthorized" in r.text or "valid Bearer token" in r.text

    def test_query_param_credentials_rejected_with_400(self):
        r = client.get("/api/notes?token=attempted_leak", headers=AUTH_HEADERS)
        assert r.status_code == 400
        assert "Credentials in URL query parameters are forbidden" in r.text

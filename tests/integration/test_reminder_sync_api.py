import pytest
from fastapi.testclient import TestClient
from main import app
import reminders

client = TestClient(app)


@pytest.fixture(autouse=True)
def init_db():
    reminders.init_reminders_db()
    import memory
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM reminders WHERE session_id LIKE 'test-%' OR client_id LIKE 'rem_test_%'")
    conn.commit()
    conn.close()
    yield
    conn = memory.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM reminders WHERE session_id LIKE 'test-%' OR client_id LIKE 'rem_test_%'")
    conn.commit()
    conn.close()


def test_api_list_reminders_empty():
    resp = client.get("/api/reminders")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert isinstance(data["reminders"], list)


def test_api_create_and_get_reminder():
    payload = {
        "title": "Test Doctor Appointment",
        "dueTime": "2026-10-27T10:00:00.000Z",
        "client_id": "rem_test_101",
        "details": "Bring insurance card",
        "recurrence": "none"
    }
    create_resp = client.post("/api/reminders", json=payload)
    assert create_resp.status_code == 200
    create_data = create_resp.json()
    assert create_data["status"] == "ok"
    rem_id = create_data["reminder"]["id"]

    # Fetch by numeric ID
    get_resp = client.get(f"/api/reminders/{rem_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["reminder"]["title"] == "Test Doctor Appointment"

    # Fetch by client_id
    get_client_resp = client.get("/api/reminders/rem_test_101")
    assert get_client_resp.status_code == 200
    assert get_client_resp.json()["reminder"]["details"] == "Bring insurance card"


def test_api_batch_sync_reminders():
    batch_payload = {
        "reminders": [
            {
                "id": "rem_test_201",
                "client_id": "rem_test_201",
                "title": "Batch Reminder 1",
                "dueTime": "2026-10-28T09:00:00.000Z",
                "status": "PENDING",
                "isCompleted": False
            },
            {
                "id": "rem_test_202",
                "client_id": "rem_test_202",
                "title": "Batch Reminder 2",
                "dueTime": "2026-10-29T15:00:00.000Z",
                "status": "PENDING",
                "isCompleted": False
            }
        ]
    }
    sync_resp = client.post("/api/reminders/sync", json=batch_payload)
    assert sync_resp.status_code == 200
    sync_data = sync_resp.json()
    assert sync_data["status"] == "ok"
    assert sync_data["synced"] == 2

    # Verify both are present in list
    list_resp = client.get("/api/reminders")
    assert list_resp.status_code == 200
    titles = [r["title"] for r in list_resp.json()["reminders"]]
    assert "Batch Reminder 1" in titles
    assert "Batch Reminder 2" in titles


def test_api_delete_reminder():
    payload = {
        "title": "Temporary Reminder",
        "dueTime": "2026-10-30T12:00:00.000Z",
        "client_id": "rem_test_301"
    }
    create_resp = client.post("/api/reminders", json=payload)
    rem_id = create_resp.json()["reminder"]["id"]

    del_resp = client.delete(f"/api/reminders/{rem_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    # 404 after deletion
    get_resp = client.get(f"/api/reminders/{rem_id}")
    assert get_resp.status_code == 404

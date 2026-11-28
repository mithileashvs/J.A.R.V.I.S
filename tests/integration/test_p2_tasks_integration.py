import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.automation.tasks import list_tasks, get_task, delete_task
from app.automation.notifications import list_notifications


@pytest.fixture
def client():
    return TestClient(app)


def test_tasks_rest_api_lifecycle(client):
    # 1. Create task via POST /tasks
    create_resp = client.post(
        "/tasks",
        json={
            "title": "Setup Docker compose cluster",
            "description": "Postgres and Redis services",
            "priority": "high",
            "progress": 10,
        },
    )
    assert create_resp.status_code == 200
    task_data = create_resp.json()["task"]
    task_id = task_data["id"]
    assert task_data["title"] == "Setup Docker compose cluster"
    assert task_data["priority"] == "high"

    # 2. Get task via GET /tasks/{task_id}
    get_resp = client.get(f"/tasks/{task_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["task"]["id"] == task_id

    # 3. List tasks via GET /tasks
    list_resp = client.get("/tasks")
    assert list_resp.status_code == 200
    tasks_list = list_resp.json()["tasks"]
    assert any(t["id"] == task_id for t in tasks_list)

    # 4. Update task via PUT /tasks/{task_id}
    update_resp = client.put(
        f"/tasks/{task_id}",
        json={
            "status": "completed",
            "progress": 100,
        },
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["task"]["status"] == "completed"
    assert update_resp.json()["task"]["progress"] == 100

    # 5. Delete task via DELETE /tasks/{task_id}
    del_resp = client.delete(f"/tasks/{task_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    # Confirm 404 after deletion
    del_again = client.get(f"/tasks/{task_id}")
    assert del_again.status_code == 404


def test_notifications_rest_api_lifecycle(client):
    # 1. Create notification via POST /notifications
    notif_resp = client.post(
        "/notifications",
        json={
            "title": "System Audit Started",
            "message": "Running security and performance audit",
            "type": "info",
        },
    )
    assert notif_resp.status_code == 200
    notif_data = notif_resp.json()["notification"]
    notif_id = notif_data["id"]

    # 2. List notifications via GET /notifications
    list_resp = client.get("/notifications")
    assert list_resp.status_code == 200
    notifs = list_resp.json()["notifications"]
    assert any(n["id"] == notif_id for n in notifs)

    # 3. Mark as read via POST /notifications/{id}/read
    read_resp = client.post(f"/notifications/{notif_id}/read")
    assert read_resp.status_code == 200
    assert read_resp.json()["is_read"] == 1

    # 4. Clear all notifications via POST /notifications/clear
    clear_resp = client.post("/notifications/clear")
    assert clear_resp.status_code == 200
    assert clear_resp.json()["cleared_count"] >= 1

    # Verify list is empty
    list_empty = client.get("/notifications")
    assert len(list_empty.json()["notifications"]) == 0


def test_chat_natural_language_task_workflow(client):
    session_id = "test_task_nl_workflow_session"

    # 1. Add task via chat
    add_resp = client.post(
        "/chat",
        json={
            "message": "Add task: Calibrate optical sensors priority urgent",
            "session_id": session_id,
        },
    )
    assert add_resp.status_code == 200
    assert any(w in add_resp.json()["response"] for w in ("Task created", "Added task:"))
    assert "Calibrate optical sensors" in add_resp.json()["response"]

    # 2. Show tasks via chat
    show_resp = client.post(
        "/chat",
        json={
            "message": "Show my tasks",
            "session_id": session_id,
        },
    )
    assert show_resp.status_code == 200
    assert "Calibrate optical sensors" in show_resp.json()["response"]

    # 3. Complete task via chat
    comp_resp = client.post(
        "/chat",
        json={
            "message": "Complete task Calibrate optical sensors",
            "session_id": session_id,
        },
    )
    assert comp_resp.status_code == 200
    assert ("marked as completed" in comp_resp.json()["response"] or "Task completed" in comp_resp.json()["response"])

    # Verify in DB that it is completed
    all_t = list_tasks()
    calib_task = next((t for t in all_t if "Calibrate optical sensors" in t.title), None)
    assert calib_task is not None
    assert calib_task.status == "completed"
    assert calib_task.progress == 100

    # Cleanup
    delete_task(calib_task.id)

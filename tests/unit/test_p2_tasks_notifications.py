import pytest
from app.automation.tasks import (
    create_task,
    list_tasks,
    get_task,
    update_task,
    delete_task,
    parse_task_command,
    Task,
)
from app.automation.notifications import (
    create_notification,
    list_notifications,
    mark_as_read,
    mark_all_read,
    clear_all_notifications,
    delete_notification,
    Notification,
)


def test_task_crud_lifecycle(tmp_path):
    # 1. Create task
    t = create_task(
        title="Deploy telemetry agent",
        description="Verify port 8000 bindings",
        priority="high",
        progress=25,
        due_date="2026-11-05T12:00:00Z",
        category="devops",
    )
    assert t.id.startswith("task_")
    assert t.title == "Deploy telemetry agent"
    assert t.priority == "high"
    assert t.status == "pending"
    assert t.progress == 25

    # Empty title should raise ValueError
    with pytest.raises(ValueError):
        create_task(title="   ")

    # 2. Get task
    fetched = get_task(t.id)
    assert fetched is not None
    assert fetched.title == t.title
    assert fetched.progress == 25

    assert get_task("nonexistent_task_id") is None

    # 3. List tasks
    all_tasks = list_tasks()
    assert any(item.id == t.id for item in all_tasks)

    # 4. Update task
    updated = update_task(t.id, progress=75, status="in_progress")
    assert updated is not None
    assert updated.progress == 75
    assert updated.status == "in_progress"

    # Status set to completed auto-promotes progress to 100
    comp_task = update_task(t.id, status="completed")
    assert comp_task is not None
    assert comp_task.status == "completed"
    assert comp_task.progress == 100

    # 5. Filter list by status
    completed_tasks = list_tasks(status="completed")
    assert any(item.id == t.id for item in completed_tasks)

    # 6. Delete task
    assert delete_task(t.id) is True
    assert get_task(t.id) is None
    assert delete_task(t.id) is False


def test_notifications_crud_lifecycle():
    # 1. Create notification
    n = create_notification(
        title="VRAM Warning",
        message="VRAM usage exceeded 85%",
        notif_type="warning",
        source="system_monitor",
    )
    assert n.id.startswith("notif_")
    assert n.title == "VRAM Warning"
    assert n.type == "warning"
    assert n.is_read == 0

    # 2. List notifications
    all_notifs = list_notifications()
    assert any(item.id == n.id for item in all_notifs)

    unread_notifs = list_notifications(unread_only=True)
    assert any(item.id == n.id for item in unread_notifs)

    # 3. Mark as read
    assert mark_as_read(n.id) is True
    unread_after = list_notifications(unread_only=True)
    assert not any(item.id == n.id for item in unread_after)

    # 4. Clear all notifications
    cleared_count = clear_all_notifications()
    assert cleared_count >= 1
    assert len(list_notifications()) == 0


def test_natural_language_task_parser():
    # 1. Create task commands
    cmd1 = parse_task_command("Add task: Finish neural net training priority high")
    assert cmd1 is not None
    assert cmd1["action"] == "create"
    assert cmd1["title"] == "Finish neural net training"
    assert cmd1["priority"] == "high"

    cmd2 = parse_task_command("Create task update dependencies [priority urgent]")
    assert cmd2 is not None
    assert cmd2["action"] == "create"
    assert cmd2["title"] == "update dependencies"
    assert cmd2["priority"] == "urgent"

    cmd3 = parse_task_command("todo: check server health")
    assert cmd3 is not None
    assert cmd3["action"] == "create"
    assert "check server health" in cmd3["title"]

    # Reminders must not be hijacked by tasks
    assert parse_task_command("remind me to call John at 5pm") is None

    # 2. List tasks commands
    list_cmd1 = parse_task_command("show my tasks")
    assert list_cmd1 == {"action": "list"}

    list_cmd2 = parse_task_command("What are my tasks?")
    assert list_cmd2 == {"action": "list"}

    list_cmd3 = parse_task_command("list tasks")
    assert list_cmd3 == {"action": "list"}

    # 3. Complete task commands
    comp_cmd1 = parse_task_command("Complete task Finish neural net training")
    assert comp_cmd1 is not None
    assert comp_cmd1["action"] == "complete"
    assert comp_cmd1["target"] == "Finish neural net training"

    comp_cmd2 = parse_task_command("Mark task task_123456 as done")
    assert comp_cmd2 is not None
    assert comp_cmd2["action"] == "complete"
    assert comp_cmd2["target"] == "task_123456"

    # 4. Unrelated message
    assert parse_task_command("What is the speed of light?") is None

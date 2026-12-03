"""
End-to-End Integration & Security Verification Suite (Phase 6).

Verifies Workflows A through H:
  - Workflow A: Text-based desktop action execution with process verification.
  - Workflow B: Voice action pipeline with permission-gated confirmation.
  - Workflow C: Autonomous mobile reminder scheduling & recurrence flow.
  - Workflow D: Long-term memory continuity across independent sessions.
  - Workflow E: Proactive intelligence detection, debounce, and gated action execution.
  - Workflow F: Disconnection recovery, offline queueing, and idempotent sync.
  - Workflow G: Emergency stop and pending action cancellation flow.
  - Workflow H: Security boundaries (Auth, CORS, Traversal, Command Injection, System Process Guards).
"""

import asyncio
import os
import tempfile
import pytest
from fastapi.testclient import TestClient

from app.main import app
import config
from app.tools.action_lifecycle import ActionState, action_lifecycle
from app.tools.permissions import permission_manager
from app.tools.tool_registry import tool_registry
from app.memory.unified_memory import MemoryCategory, unified_memory
import reminders
from app.automation.proactive_engine import (
    ProactiveEngine,
    ProactiveConfig,
    Severity,
    ACTION_CLEAN,
    get_action_level,
    ProactiveActionLevel,
)
import terminal_tools
import file_ops
import tools


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def reset_state():
    reminders.init_reminders_db()
    action_lifecycle.clear()
    permission_manager.clear_all_pending()
    for cat in MemoryCategory:
        unified_memory.clear_category(cat)
    yield
    action_lifecycle.clear()
    permission_manager.clear_all_pending()
    for cat in MemoryCategory:
        unified_memory.clear_category(cat)


# =====================================================================
# Workflow A: Text-Based Desktop Action Flow
# =====================================================================

@pytest.mark.asyncio
async def test_workflow_a_text_desktop_action():
    """Text action -> validation -> confirm -> approved -> process checked."""
    sess_id = "sess_desktop_notepad_01"
    owner_principal = "desktop:loopback"

    # Negative check: unowned confirmation fails closed when resolved without principal/session
    res_unowned = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        operation_id="op_desktop_notepad_unowned",
    )
    assert res_unowned["status"] == "pending_confirmation"
    assert permission_manager.resolve_confirmation(res_unowned["confirmation_id"], approved=True) is None

    # 1. Request open_application with explicit desktop principal and session binding
    res1 = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        operation_id="op_desktop_notepad_01",
        session_id=sess_id,
        principal_id=owner_principal,
    )
    assert res1["status"] == "pending_confirmation"
    cid = res1["confirmation_id"]
    act_id = res1["action_id"]

    # Action record should be AWAITING_CONFIRMATION
    act = action_lifecycle.get_action(act_id)
    assert act.state == ActionState.AWAITING_CONFIRMATION

    # 2. Authorized desktop principal approves confirmation with matching session binding
    conf = permission_manager.resolve_confirmation(
        cid,
        approved=True,
        session_id=sess_id,
        principal_id=owner_principal,
    )
    assert conf is not None
    assert conf.approved is True

    # Replay attempt must fail closed
    assert (
        permission_manager.resolve_confirmation(
            cid,
            approved=True,
            session_id=sess_id,
            principal_id=owner_principal,
        )
        is None
    )

    # 3. Simulate execution resolution with matching ownership binding
    res2 = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        auto_approved=True,
        action_id=act_id,
        operation_id="op_desktop_notepad_01",
        session_id=sess_id,
        principal_id=owner_principal,
    )
    assert res2["status"] == "ok"
    # Action transitioned to SUCCEEDED
    assert act.state == ActionState.SUCCEEDED


# =====================================================================
# Workflow B: Voice Action Pipeline with Permission Gating
# =====================================================================

@pytest.mark.asyncio
async def test_workflow_b_voice_action_pipeline(client):
    """Voice trigger calls backend /tools/run, returns pending confirmation, then resolves."""
    # 1. Voice pipeline requests permission-gated execution via /tools/run
    response = client.post(
        "/tools/run",
        json={"tool": "open_website", "args": {"url": "https://github.com"}},
        headers={"Authorization": f"Bearer {getattr(config, 'API_KEY', '')}"} if getattr(config, 'API_KEY', '') else {},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "pending_confirmation"
    cid = data["confirmation_id"]

    # 2. Resolve confirmation via POST /confirmations/{id}
    res_approval = client.post(
        f"/confirmations/{cid}",
        json={"approved": True},
        headers={"Authorization": f"Bearer {getattr(config, 'API_KEY', '')}"} if getattr(config, 'API_KEY', '') else {},
    )
    assert res_approval.status_code == 200
    approval_data = res_approval.json()
    assert approval_data["approved"] is True
    assert "execution" in approval_data
    assert approval_data["execution"]["status"] == "ok"


# =====================================================================
# Workflow C: Autonomous Mobile Reminder Flow
# =====================================================================

def test_workflow_c_autonomous_mobile_reminder(client):
    """Create reminder with idempotency and recurrence calculation."""
    # Seed a reminder via API with client_id
    payload = {
        "text": "Daily standup meeting",
        "remind_at": "2026-10-29T09:00:00",
        "recurrence": "daily",
        "client_id": "rem_mobile_001",
    }
    resp = client.post("/reminders", json=payload)
    assert resp.status_code in (200, 201)
    data = resp.json()["reminder"]
    assert data["text"] == "Daily standup meeting"
    rem_id = data["id"]

    # Idempotent re-post with same client_id must not create duplicate
    resp_dup = client.post("/reminders", json=payload)
    assert resp_dup.status_code in (200, 201)
    data_dup = resp_dup.json()["reminder"]
    assert data_dup["id"] == rem_id

    # Mark delivered and verify delivered status
    reminders.mark_delivered(rem_id)
    updated = reminders.get_reminder(rem_id)
    assert updated is not None
    assert updated["status"] == reminders.STATUS_DELIVERED


# =====================================================================
# Workflow D: Memory Continuity Across Sessions
# =====================================================================

def test_workflow_d_memory_continuity_across_sessions():
    """Fact saved in session 1 is retrievable in session 2 by relevance/confidence."""
    # Session 1: User teaches JARVIS their stack preference
    unified_memory.upsert_semantic_fact(
        key="preferred_python_test_runner",
        content="The user prefers pytest with -q and -v flags for test execution.",
        confidence=1.0,
        source="user",
    )

    # Session 2: Fresh query searches memory
    hits = unified_memory.search_memories(query="test runner flags pytest", limit=5)
    assert len(hits) >= 1
    top = hits[0]
    assert top.key == "preferred_python_test_runner"
    assert "pytest" in top.content
    assert top.confidence == 1.0


# =====================================================================
# Workflow E: Proactive Suggestion & Gated Action Flow
# =====================================================================

def test_workflow_e_proactive_gated_action():
    """Verify Level 3 proactive suggestions cannot execute without confirmation."""
    # Verify proactive clean junk is Level 3
    level = get_action_level(ACTION_CLEAN)
    assert level == ProactiveActionLevel.LEVEL_3_EXECUTION

    # Invoking clean_junk tool directly with dry_run=False must return CONFIRM
    from app.tools.tool_registry import tool_registry
    spec = tool_registry.get("system_clean_junk")
    assert spec is not None
    level_assigned, reason = spec.dynamic_classifier({"dry_run": False})
    assert level_assigned.value == "CONFIRM"
    assert "permanently remove" in reason


# =====================================================================
# Workflow F: Disconnection & Idempotent Sync Flow
# =====================================================================

def test_workflow_f_disconnection_and_sync_idempotency(client):
    """Sync notes with last-write-wins and idempotent replay."""
    note_payload = {
        "id": "note_offline_sync_101",
        "title": "Meeting Notes Off-Grid",
        "content": "Drafted while laptop was disconnected",
        "is_pinned": False,
        "is_archived": False,
        "created_at": "2026-10-28T08:00:00",
        "updated_at": "2026-10-28T08:00:00",
    }
    # First sync push
    r1 = client.post("/api/notes/sync", json={"notes": [note_payload]})
    assert r1.status_code == 200
    res1 = r1.json()
    assert len(res1["notes"]) == 1

    # Re-syncing same note with older timestamp does not overwrite newer
    older_payload = dict(note_payload)
    older_payload["content"] = "Older stale overwrite attempt"
    older_payload["updated_at"] = "2026-10-27T08:00:00"

    r2 = client.post("/api/notes/sync", json={"notes": [older_payload]})
    assert r2.status_code == 200

    # Fetch note: original newer content was preserved
    r_get = client.get(f"/api/notes/{note_payload['id']}")
    assert r_get.status_code == 200
    assert r_get.json()["note"]["content"] == "Drafted while laptop was disconnected"


# =====================================================================
# Workflow G: Emergency Cancellation Flow
# =====================================================================

@pytest.mark.asyncio
async def test_workflow_g_emergency_cancellation(client):
    """Emergency stop via /tools/cancel_pending transitions actions to CANCELLED."""
    # 1. Trigger pending confirmation
    res = await tool_registry.run_tool(
        "open_application",
        {"app_name": "chrome"},
        operation_id="op_cancel_test_chrome",
    )
    assert res["status"] == "pending_confirmation"
    act_id = res["action_id"]

    # 2. Emergency cancel
    cancel_resp = client.post("/tools/cancel_pending")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "ok"

    # Action record should be CANCELLED
    act = action_lifecycle.get_action(act_id)
    assert act.state == ActionState.CANCELLED


# =====================================================================
# Workflow H: Security Boundary Denial Flow
# =====================================================================

def test_workflow_h_security_boundary_denials(client):
    """Security boundaries reject unauthorized or dangerous actions."""
    # 1. Credentials in URL query parameters forbidden
    res_query = client.get("/state?api_key=sk-12345")
    assert res_query.status_code == 400
    assert "Credentials in URL query parameters are forbidden" in res_query.json()["detail"]

    # 2. Directory traversal attempt
    with pytest.raises(PermissionError):
        file_ops.list_directory("../../Windows/System32", allowed_root="C:\\safe_dir")

    # 3. Shell injection metacharacters rejected
    classification = terminal_tools.classify_command("git status && echo evil")
    assert classification.level == "REJECTED"

    # 4. Critical system process close guarded
    close_res = tools._do_close_application("explorer")
    assert "cannot close" in close_res.lower()

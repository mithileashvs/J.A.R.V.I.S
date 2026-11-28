"""
Tests for active workflow SQLite persistence and restart recovery (Sprint 1 Task 4).
"""

import pytest
import sqlite3
from app.automation.workflow_engine import (
    WorkflowEngine,
    Workflow,
    WorkflowStep,
    WorkflowKindSpec,
    WorkflowStatus,
    StepStatus,
    StepOutcome,
    AutonomyLevel,
    StepResult,
)
import os
from app.config import DB_PATH

def _effective_db_path() -> str:
    import app.config as config
    return os.getenv("JARVIS_DB_PATH", getattr(config, "DB_PATH", "jarvis_memory.db"))


def _dummy_build_steps(**kwargs):
    return [
        WorkflowStep(description="Step 1: Check environment", handler_key="dummy_check"),
        WorkflowStep(description="Step 2: Ask user confirmation", handler_key="dummy_ask"),
        WorkflowStep(description="Step 3: Apply changes", tool_name="dummy_tool"),
    ]


@pytest.fixture
def clean_engine():
    engine = WorkflowEngine()
    engine.register_kind(WorkflowKindSpec(name="test_kind", build_steps=_dummy_build_steps))
    yield engine
    # Cleanup any test workflows from DB
    try:
        conn = sqlite3.connect(_effective_db_path())
        conn.execute("DELETE FROM active_workflows WHERE kind = 'test_kind'")
        conn.commit()
        conn.close()
    except Exception:
        pass


def test_workflow_creation_persists_to_sqlite(clean_engine):
    """Workflow creation immediately persists the record into active_workflows table."""
    wf = clean_engine.create_workflow(
        kind="test_kind",
        user_request="review project setup",
        session_id="sess_test_persist",
    )
    assert wf.id in clean_engine._workflows

    conn = sqlite3.connect(_effective_db_path())
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM active_workflows WHERE id = ?", (wf.id,)).fetchone()
    conn.close()

    assert row is not None
    assert row["kind"] == "test_kind"
    assert row["user_request"] == "review project setup"
    assert row["status"] == WorkflowStatus.CREATED.value
    assert row["current_step"] == 0


def test_workflow_restart_restores_active_state(clean_engine):
    """Simulated process restart restores active workflows into memory."""
    wf = clean_engine.create_workflow(
        kind="test_kind",
        user_request="review project setup",
        session_id="sess_test_restart",
    )
    # Simulate step 1 completion and workflow waiting for user
    wf.steps[0].status = StepStatus.DONE
    wf.steps[0].outcome = StepOutcome.VERIFIED_SUCCESS
    wf.current_step = 1
    wf.status = WorkflowStatus.WAITING_FOR_USER
    wf.pending_input = {"question": "Should we proceed?"}
    clean_engine._save_workflow_to_db(wf)

    # Simulate restart by instantiating a completely new WorkflowEngine instance
    new_engine = WorkflowEngine()
    new_engine.register_kind(WorkflowKindSpec(name="test_kind", build_steps=_dummy_build_steps))

    restored_wf = new_engine.get(wf.id)
    assert restored_wf is not None
    assert restored_wf.id == wf.id
    assert restored_wf.status == WorkflowStatus.WAITING_FOR_USER
    assert restored_wf.current_step == 1
    assert restored_wf.steps[0].status == StepStatus.DONE
    assert restored_wf.pending_input == {"question": "Should we proceed?"}
    # Verify latest_by_session mapping was restored
    assert new_engine.latest_for_session("sess_test_restart").id == wf.id


def test_running_workflow_on_restart_pauses_to_prevent_duplicate_execution(clean_engine):
    """If the system was killed while RUNNING, restart safely pauses it to prevent duplicate execution."""
    wf = clean_engine.create_workflow(
        kind="test_kind",
        user_request="long running task",
        session_id="sess_test_dup",
    )
    wf.current_step = 1
    wf.status = WorkflowStatus.RUNNING
    clean_engine._save_workflow_to_db(wf)

    # Restart
    new_engine = WorkflowEngine()
    restored_wf = new_engine.get(wf.id)

    assert restored_wf is not None
    # Must NOT remain RUNNING (prevents duplicate execution of in-flight action)
    assert restored_wf.status in (WorkflowStatus.INTERRUPTED, WorkflowStatus.PAUSED)
    assert ("interrupted" in restored_wf.stopped_reason.lower() or "paused for safety" in restored_wf.stopped_reason.lower())
    assert restored_wf.current_step == 1


def test_terminal_workflows_not_restored_as_active(clean_engine):
    """Completed, failed, or cancelled workflows are not restored as active."""
    for term_status in (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED):
        wf = clean_engine.create_workflow(
            kind="test_kind",
            user_request=f"task {term_status.value}",
            session_id=f"sess_{term_status.value}",
        )
        wf.status = term_status
        clean_engine._save_workflow_to_db(wf)

        # Clear in-memory cache
        clean_engine._workflows.clear()

        # Call restore
        clean_engine.restore_active_workflows()
        assert clean_engine.get(wf.id) is None

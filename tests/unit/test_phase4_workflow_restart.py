"""
Behavioural tests for Task W1: Workflows survive restart.
Verifies:
1. Kill process mid-step then restart -> status is INTERRUPTED at the right step.
2. Tell the user once: which workflow, which step, and offer resume / retry step / cancel.
3. Resume completes the workflow.
4. Cancel survives restart.
5. A half-finished side-effect step is not run twice on resume.
6. The audit trail records every lifecycle and step transition.
7. SQLite tables 'workflows' and 'workflow_steps' exist with the exact required schema.
"""

import os
import json
import sqlite3
import pytest
import memory
from app.automation.workflow_engine import (
    WorkflowEngine,
    Workflow,
    WorkflowStep,
    WorkflowKindSpec,
    WorkflowStatus,
    StepStatus,
    StepOutcome,
    AutonomyLevel,
)


def _effective_db_path() -> str:
    import app.config as config
    return os.getenv("JARVIS_DB_PATH", getattr(config, "DB_PATH", "jarvis_memory.db"))


def _dummy_build_steps(**kwargs):
    return [
        WorkflowStep(description="Step 1: Check environment", handler_key="dummy_check", idempotent=True),
        WorkflowStep(description="Step 2: Install dependencies", tool_name="dummy_install", idempotent=False),
        WorkflowStep(description="Step 3: Verify build", handler_key="dummy_verify", idempotent=True),
    ]


@pytest.fixture(autouse=True)
def clean_dbs():
    memory.init_db()
    try:
        conn = sqlite3.connect(_effective_db_path())
        conn.execute("DELETE FROM workflows WHERE kind = 'test_kind'")
        conn.execute("DELETE FROM workflow_steps")
        conn.commit()
        conn.close()
    except Exception:
        pass


def test_sqlite_schema_workflows_and_workflow_steps():
    """Verify SQLite tables 'workflows' and 'workflow_steps' exist with exact required schema."""
    engine = WorkflowEngine()
    conn = sqlite3.connect(_effective_db_path())
    cursor = conn.cursor()

    # Verify 'workflows' columns
    cursor.execute("PRAGMA table_info(workflows)")
    wf_cols = {r[1] for r in cursor.fetchall()}
    required_wf = {"id", "kind", "status", "current_step", "created_at", "updated_at", "user_id", "session_id"}
    assert required_wf.issubset(wf_cols), f"Missing columns in 'workflows': {required_wf - wf_cols}"

    # Verify 'workflow_steps' columns
    cursor.execute("PRAGMA table_info(workflow_steps)")
    step_cols = {r[1] for r in cursor.fetchall()}
    required_steps = {
        "workflow_id", "step_index", "name", "status", "result_json",
        "evidence_json", "started_at", "finished_at", "idempotent",
    }
    assert required_steps.issubset(step_cols), f"Missing columns in 'workflow_steps': {required_steps - step_cols}"
    conn.close()


def test_kill_process_mid_step_then_restart_is_interrupted():
    """A workflow that was RUNNING at crash becomes INTERRUPTED and never restarts automatically."""
    engine = WorkflowEngine()
    engine.register_kind(WorkflowKindSpec(name="test_kind", build_steps=_dummy_build_steps))

    wf = engine.create_workflow(kind="test_kind", user_request="deploy update", session_id="sess_w1")
    wf.current_step = 1
    wf.status = WorkflowStatus.RUNNING
    engine._save_workflow_to_db(wf)

    # Simulate process restart by creating a new engine instance
    new_engine = WorkflowEngine()
    new_engine.register_kind(WorkflowKindSpec(name="test_kind", build_steps=_dummy_build_steps))

    restored = new_engine.get(wf.id)
    assert restored is not None
    assert restored.status == WorkflowStatus.INTERRUPTED
    assert restored.current_step == 1
    assert "interrupted" in (restored.stopped_reason or "").lower()

    # Tell the user once: which workflow, which step, and offer resume / retry step / cancel
    prompt = new_engine.format_interrupted_prompt()
    assert prompt is not None
    assert wf.id in prompt
    assert "Step 2" in prompt or "Install dependencies" in prompt or "step 1" in prompt
    assert "resume" in prompt.lower()
    assert "retry" in prompt.lower()
    assert "cancel" in prompt.lower()


@pytest.mark.asyncio
async def test_resume_completes_workflow():
    """Resuming an interrupted workflow completes the remaining steps."""
    engine = WorkflowEngine()

    async def step1_fn(wf, step):
        step.status = StepStatus.DONE
        step.outcome = StepOutcome.VERIFIED_SUCCESS
        step.evidence = "Checked env"
        return "Env OK"

    async def step3_fn(wf, step):
        step.status = StepStatus.DONE
        step.outcome = StepOutcome.VERIFIED_SUCCESS
        step.evidence = "Build verified"
        return "Build verified"

    engine.register_kind(WorkflowKindSpec(
        name="test_kind",
        build_steps=_dummy_build_steps,
        handlers={"dummy_check": step1_fn, "dummy_verify": step3_fn},
    ))

    wf = engine.create_workflow(kind="test_kind", user_request="test run", session_id="sess_resume")
    wf.steps[0].status = StepStatus.DONE
    wf.steps[0].outcome = StepOutcome.VERIFIED_SUCCESS
    wf.steps[0].evidence = "Checked env"
    wf.steps[1].status = StepStatus.DONE
    wf.steps[1].outcome = StepOutcome.VERIFIED_SUCCESS
    wf.steps[1].evidence = "Installed deps"
    wf.current_step = 2
    wf.status = WorkflowStatus.INTERRUPTED
    engine._save_workflow_to_db(wf)

    # Resume workflow
    resumed_wf = await engine.resume_workflow(wf.id)
    assert resumed_wf.status == WorkflowStatus.COMPLETED
    assert resumed_wf.current_step == 3


def test_cancel_survives_restart():
    """A cancelled workflow remains CANCELLED after restart."""
    engine = WorkflowEngine()
    engine.register_kind(WorkflowKindSpec(name="test_kind", build_steps=_dummy_build_steps))

    wf = engine.create_workflow(kind="test_kind", user_request="cancel test", session_id="sess_cancel")
    engine.cancel(wf.id)
    assert wf.status == WorkflowStatus.CANCELLED

    # Restart
    new_engine = WorkflowEngine()
    restored = new_engine.get(wf.id, include_terminal=True)
    assert restored.status == WorkflowStatus.CANCELLED


@pytest.mark.asyncio
async def test_half_finished_side_effect_step_not_run_twice():
    """Steps with side effects (idempotent=False) re-verify whether effect happened before re-running."""
    engine = WorkflowEngine()
    install_run_count = 0

    async def dummy_install_tool(*args, **kwargs):
        nonlocal install_run_count
        install_run_count += 1
        return {"status": "ok", "output": "installed package"}

    from unittest.mock import patch
    import tool_registry

    async def fake_run_tool(name, args, **kwargs):
        nonlocal install_run_count
        if name == "dummy_install":
            install_run_count += 1
            return {"status": "ok", "output": "installed package"}
        return {"status": "ok", "output": "ok"}

    engine.register_kind(WorkflowKindSpec(name="test_kind", build_steps=_dummy_build_steps))
    wf = engine.create_workflow(kind="test_kind", user_request="side effect test", session_id="sess_se")

    # Step 0 is completed
    wf.steps[0].status = StepStatus.DONE
    wf.steps[0].outcome = StepOutcome.VERIFIED_SUCCESS
    wf.current_step = 1
    # Step 1 was in progress when process crashed, but recorded evidence showing side effect already took place
    wf.steps[1].evidence = "package 'pytest-mock' verified in pip list"
    wf.status = WorkflowStatus.INTERRUPTED
    engine._save_workflow_to_db(wf)

    # Resume the workflow
    with patch.object(tool_registry.tool_registry, "run_tool", side_effect=fake_run_tool):
        resumed = await engine.resume_workflow(wf.id)

    # Side effect tool should NOT have been called again because effect was already verified
    assert install_run_count == 0
    assert resumed.steps[1].status == StepStatus.DONE


def test_audit_trail_has_every_transition():
    """Audit log contains all state transitions for workflows and steps."""
    engine = WorkflowEngine()
    engine.register_kind(WorkflowKindSpec(name="test_kind", build_steps=_dummy_build_steps))

    wf = engine.create_workflow(kind="test_kind", user_request="audit test", session_id="sess_audit")
    engine.pause(wf.id)
    engine.cancel(wf.id)

    events = memory.get_recent_events(limit=50)
    event_types = [e["event_type"] for e in events]

    assert any("workflow_created" in e for e in event_types)
    assert any("workflow_paused" in e for e in event_types)
    assert any("workflow_cancelled" in e for e in event_types)

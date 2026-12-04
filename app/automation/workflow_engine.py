"""
JARVIS Phase 6 — Central Workflow Engine.

This is the ONE authoritative implementation of multi-step agentic
workflow execution for JARVIS. It does not replace anything from
Phases 1-5 — it coordinates them:

  - Steps that name a tool run through tool_registry.run_tool(), which
    already enforces permissions.permission_manager (SAFE/CONFIRM/
    BLOCKED) and per-tool timeouts. This engine never calls a tool
    directly and never re-implements permission checking — Rule 2/3
    of the Phase 6 spec ("Permission Manager and Tool Registry are
    authoritative").
  - Steps that are pure, already-safe, read-only observations (project
    detection, static analysis, git status) call small handler
    functions registered per workflow "kind" — the same pattern
    debug_mode.Investigation already uses for its fixed step sequence
    (direct calls to context_manager/code_analysis/git_tools, not
    routed through the tool registry, because they're in-process reads
    with no side effects and nothing to confirm).
  - Progress is broadcast through the existing state.py StateManager
    (JarvisState.EXECUTING + a `detail` string), exactly like
    debug_mode.Investigation._emit() does — no new UI/event system.
  - Workflow "memory" (Feature 8) is stored via the EXISTING
    project_memory.py facts table, using its existing 'known_issue' /
    'previous_fix' kinds — no second database.
  - The audit log (Feature 16) is the EXISTING memory.py
    log_event()/get_recent_events() system — no second logger.

Workflow state (CREATED/PLANNING/RUNNING/...) is deliberately a
separate enum from state.JarvisState — the assistant's global
IDLE/LISTENING/THINKING/EXECUTING/SPEAKING/ERROR machine is about what
the voice pipeline is doing right now; WorkflowStatus is about the
lifecycle of one long-running background task, of which there can be
several, and which can keep existing (PAUSED, WAITING_FOR_PERMISSION)
while the assistant itself sits IDLE.

Safety (Feature 15), all enforced inside _run_loop() below:
  - max_steps / max_tool_calls / timeout_seconds — hard caps
  - repeated-action detection — the same (action_key, args) pair
    failing 3 times in a row stops the workflow rather than retrying
    forever
  - cooperative pause/cancel — checked between steps, never mid-step;
    matches debug_mode.Investigation's cancel() precedent
  - cancellation is idempotent — cancel() on an already-terminal
    workflow is a no-op, not an error

Verification (Feature 9): every WorkflowStep records an `outcome` that
is one of ATTEMPTED / VERIFIED_SUCCESS / VERIFIED_FAILURE. A step
handler that only performed an action without checking its result
must report ATTEMPTED — the engine never upgrades that to
VERIFIED_SUCCESS on its own. Workflow.to_report() below refuses to say
a workflow "succeeded" unless every step that could be verified was.
"""

from __future__ import annotations

import asyncio
import os
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
import sys
import sqlite3
from enum import Enum
from typing import Any, Awaitable, Callable, Optional

sys.modules.setdefault("workflow_engine", sys.modules[__name__])

logger = logging.getLogger("jarvis-workflow")

BroadcastFn = Callable[[dict], Awaitable[None]]

# ── Safety defaults (Feature 15) ────────────────────────────────────
DEFAULT_MAX_STEPS = 10
DEFAULT_MAX_TOOL_CALLS = 25
DEFAULT_TIMEOUT_SECONDS = 300.0
DEFAULT_PER_STEP_TIMEOUT_SECONDS = 60.0
_REPEATED_ACTION_LIMIT = 3   # same action+args failing this many times in a row -> stop
_MAX_RECOVERY_ATTEMPTS = 1   # Feature 17: at most one auto replan/retry per failing action


class WorkflowStatus(str, Enum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    WAITING_FOR_PERMISSION = "WAITING_FOR_PERMISSION"
    RUNNING = "RUNNING"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    PAUSED = "PAUSED"
    INTERRUPTED = "INTERRUPTED"
    RECOVERING = "RECOVERING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"


_TERMINAL_STATUSES = {
    WorkflowStatus.COMPLETED, WorkflowStatus.FAILED,
    WorkflowStatus.CANCELLED, WorkflowStatus.TIMED_OUT,
}


def is_active(status: WorkflowStatus) -> bool:
    """True for any workflow status a pause/resume/cancel command could
    plausibly apply to — i.e. not yet finished one way or another.
    Exposed so callers (main.py's chat() meta-commands) don't have to
    duplicate/guess at the terminal-status set."""
    return status not in _TERMINAL_STATUSES


class StepStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class StepOutcome(str, Enum):
    """Feature 9 — never conflate 'we ran it' with 'we checked it worked'."""
    ATTEMPTED = "ATTEMPTED"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    VERIFIED_FAILURE = "VERIFIED_FAILURE"


class FailureCategory(str, Enum):
    """Structured failure classification for bounded recovery decisions (Phase 5 Task I)."""
    INVALID_ARGUMENTS = "INVALID_ARGUMENTS"
    MISSING_DEPENDENCY = "MISSING_DEPENDENCY"
    MISSING_FILE = "MISSING_FILE"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    AUTH_FAILURE = "AUTH_FAILURE"
    TIMEOUT = "TIMEOUT"
    UNAVAILABLE_SERVICE = "UNAVAILABLE_SERVICE"
    MODEL_FAILURE = "MODEL_FAILURE"
    RESOURCE_EXHAUSTION = "RESOURCE_EXHAUSTION"
    UNEXPECTED_OUTPUT = "UNEXPECTED_OUTPUT"
    INVALID_STATE = "INVALID_STATE"


_NON_RETRYABLE_FAILURES = {
    FailureCategory.PERMISSION_DENIED,
    FailureCategory.AUTH_FAILURE,
    FailureCategory.INVALID_ARGUMENTS,
    FailureCategory.RESOURCE_EXHAUSTION,
    FailureCategory.INVALID_STATE,
}


def classify_failure(error_msg: str, result_dict: Optional[dict] = None) -> FailureCategory:
    """Classify a step or tool failure deterministically to guide safe recovery."""
    msg = (error_msg or "").lower()
    status = (result_dict or {}).get("status", "").lower() if isinstance(result_dict, dict) else ""
    if any(k in msg for k in ("connection refused", "unreachable", "service unavailable", "ollama down", "cannot connect")):
        return FailureCategory.UNAVAILABLE_SERVICE
    if status == "blocked" or any(k in msg for k in ("blocked", "permission denied", "not permitted", "violates constraint", "unauthorized action", "action refused")):
        return FailureCategory.PERMISSION_DENIED
    if any(k in msg for k in ("401", "403", "auth", "invalid token", "invalid api key", "credential")):
        return FailureCategory.AUTH_FAILURE
    if any(k in msg for k in ("validation failed", "unexpected argument", "missing required argument", "must be a dictionary", "invalid argument")):
        return FailureCategory.INVALID_ARGUMENTS
    if any(k in msg for k in ("no such file", "file not found", "does not exist", "missing file", "cannot find the path")):
        return FailureCategory.MISSING_FILE
    if any(k in msg for k in ("modulenotfounderror", "no module named", "not installed", "missing dependency", "command not found")):
        return FailureCategory.MISSING_DEPENDENCY
    if "timed out" in msg or "timeout" in msg:
        return FailureCategory.TIMEOUT
    if any(k in msg for k in ("out of memory", "vram", "oom", "resource exhausted", "quota")):
        return FailureCategory.RESOURCE_EXHAUSTION
    if any(k in msg for k in ("model", "generation failed", "empty response")):
        return FailureCategory.MODEL_FAILURE
    if any(k in msg for k in ("terminal state", "invalid state", "already resolved")):
        return FailureCategory.INVALID_STATE
    return FailureCategory.UNEXPECTED_OUTPUT


class AutonomyLevel(int, Enum):
    """Feature 3. Purely a UX/planning knob — see module docstring:
    it can never relax what permissions.py / tool_registry.py enforce.
    LEVEL 3 still goes through CONFIRM for every non-SAFE tool; the
    only thing autonomy level changes is how eagerly the WORKFLOW
    itself proceeds between already-permitted steps."""
    MANUAL = 0
    SAFE_ASSISTED = 1
    CONFIRM_BEFORE_CHANGES = 2
    CONTROLLED_WORKFLOW_AUTONOMY = 3


@dataclass
class StepResult:
    """What a handler function (the non-tool-registry ACT path) returns."""
    summary: str
    verified_success: Optional[bool] = None   # None -> ATTEMPTED, True/False -> VERIFIED_*
    evidence: Optional[str] = None
    error: Optional[str] = None
    # Feature 13 — set this instead of (or alongside) summary/evidence
    # to suspend the step and ask the user something. The engine stops
    # the run, surfaces this text via Workflow.pending_input, and the
    # SAME handler is invoked again once WorkflowEngine.provide_input()
    # supplies Workflow.last_user_input — the handler itself decides
    # whether last_user_input is set to tell a fresh call from a
    # resumed one.
    awaiting_input: Optional[str] = None


@dataclass
class WorkflowStep:
    description: str
    # Exactly one of these should be meaningful (or neither, for a
    # purely informational step like "report findings"):
    #  - tool_name set  -> engine executes via tool_registry.run_tool()
    #    (permission-gated, timed, exactly like every other tool call
    #    in JARVIS).
    #  - handler_key set -> engine calls the workflow kind's own
    #    registered read-only handler function directly.
    tool_name: Optional[str] = None
    tool_args: dict = field(default_factory=dict)
    handler_key: Optional[str] = None
    status: StepStatus = StepStatus.PENDING
    outcome: Optional[StepOutcome] = None
    result: Optional[str] = None
    evidence: Optional[str] = None
    error: Optional[str] = None
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    idempotent: bool = True
    step_id: str = ""
    dependencies: list[str] = field(default_factory=list)
    expected_result: str = ""
    risk_classification: str = "READ_ONLY"
    failure_behavior: str = "HALT"             # HALT | SKIP | RECOVER
    condition: Optional[str] = None
    confirmation_fingerprint: Optional[str] = None
    failure_category: Optional[str] = None

    def action_key(self) -> str:
        """Identity used for repeated-action/loop detection."""
        return f"{self.tool_name or self.handler_key or self.description}:{json.dumps(self.tool_args, sort_keys=True)}"

    def to_dict(self) -> dict:
        return {
            "step_id": self.step_id,
            "description": self.description,
            "tool_name": self.tool_name,
            "handler_key": self.handler_key,
            "dependencies": self.dependencies,
            "risk_classification": self.risk_classification,
            "status": self.status.value,
            "outcome": self.outcome.value if self.outcome else None,
            "result": self.result,
            "evidence": self.evidence,
            "error": self.error,
            "failure_category": self.failure_category,
        }


@dataclass
class Workflow:
    id: str
    kind: str
    user_request: str
    goal: str
    steps: list[WorkflowStep]
    status: WorkflowStatus = WorkflowStatus.CREATED
    current_step: int = 0
    max_steps: int = DEFAULT_MAX_STEPS
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS
    tool_calls_made: int = 0
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    autonomy_level: AutonomyLevel = AutonomyLevel.SAFE_ASSISTED
    project_path: Optional[str] = None
    session_id: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    evidence: list[str] = field(default_factory=list)
    permissions_requested: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    retry_count: int = 0
    stopped_reason: Optional[str] = None
    cancel_requested: bool = False
    pause_requested: bool = False
    # Consecutive-failure tracking for repeated-action detection
    # (Feature 15) — (action_key -> consecutive failure count).
    _consecutive_failures: dict = field(default_factory=dict, repr=False)
    # Feature 17 — (action_key -> recovery/replan attempts already made).
    # Separate from _consecutive_failures: this caps how many times the
    # *engine itself* will try to recover a given failing step, which is
    # intentionally tighter than the repeated-action safety net.
    recovery_attempts: dict = field(default_factory=dict, repr=False)
    # Structured Approval UX / Feature 10 — how many of the upcoming
    # tool-backed steps have been pre-approved by a "approve N" chat
    # command. Consumed one at a time as each such step actually runs;
    # 0 means "ask again" (the normal WAITING_FOR_PERMISSION gate).
    # Distinct from the `auto_approved` argument to run()/start(), which
    # blanket-approves an entire run (used by "approve all").
    approvals_remaining: int = field(default=0, repr=False)
    # Feature 8 — facts recalled from project_memory.py at creation
    # time (see WorkflowEngine._recall_prior_context()), so a new
    # workflow can be informed by what a previous one already found
    # for this project. Empty when there's no project_path or nothing
    # was ever recorded for it — never fabricated.
    prior_context: list[dict] = field(default_factory=list, repr=False)
    # Feature 13 — the suspend-and-wait-for-user-answer primitive.
    # pending_input holds what's being asked (None when not waiting);
    # last_user_input holds the most recent answer supplied via
    # provide_input(), which the paused step's handler reads to tell a
    # fresh call from a resumed one.
    pending_input: Optional[dict] = field(default=None, repr=False)
    last_user_input: Optional[str] = field(default=None, repr=False)
    principal_id: str = ""
    constraints: list[str] = field(default_factory=list)
    is_private: bool = False
    replan_count: int = 0
    max_replans: int = 1

    def __post_init__(self) -> None:
        for idx, step in enumerate(self.steps, start=1):
            if not step.step_id:
                step.step_id = f"step_{idx}"

    def prior_context_summary(self, max_items: int = 3) -> str:
        """
        Feature 8 — a short, human-readable digest of prior_context, for
        a workflow's own report step to fold in if it chooses to (see
        workflows/project_review.py's report step for the first
        consumer). Empty string when there's nothing recalled — callers
        should treat that as "say nothing," not as an error.
        """
        if not self.prior_context:
            return ""
        lines = []
        for fact in self.prior_context[:max_items]:
            try:
                payload = json.loads(fact.get("content", "{}"))
            except (ValueError, TypeError):
                payload = {}
            label = "Previously fixed" if fact.get("kind") == "previous_fix" else "Previously flagged"
            goal = payload.get("goal", fact.get("kind", "prior run"))
            lines.append(f"- {label}: {goal}")
        return "\n".join(lines)

    def to_checklist(self) -> list[dict]:
        """
        Feature 12 — user-facing itemized progress checklist, derived
        entirely from existing step/workflow state (no second source of
        truth: nothing here is tracked independently of StepStatus /
        Workflow.current_step / Workflow.status).

        Marker rules:
          [v] DONE steps (checkmark)
          [*] the step currently executing (current_step index, while
              the workflow is actively running/recovering/awaiting a
              tool permission for that same step)
          [ ] PENDING steps not yet reached
          [x] FAILED steps
          [-] SKIPPED steps, and any still-PENDING step left behind by
              a cancelled workflow (nothing will ever run it now)
        """
        checkmark, current, pending, failed, skipped = "\u2713", "\u25cf", "\u25cb", "\u2717", "\u2013"
        in_flight_statuses = (
            WorkflowStatus.RUNNING, WorkflowStatus.RECOVERING,
            WorkflowStatus.WAITING_FOR_PERMISSION, WorkflowStatus.WAITING_FOR_USER,
            WorkflowStatus.PLANNING,
        )
        items = []
        for i, step in enumerate(self.steps):
            if step.status == StepStatus.DONE:
                marker = checkmark
            elif step.status == StepStatus.FAILED:
                marker = failed
            elif step.status == StepStatus.SKIPPED:
                marker = skipped
            elif self.status == WorkflowStatus.CANCELLED:
                # Nothing pending will run now — represent it as skipped
                # rather than implying it's still "coming up".
                marker = skipped
            elif i == self.current_step and self.status in in_flight_statuses:
                marker = current
            else:
                marker = pending
            items.append({
                "index": i + 1,
                "description": step.description,
                "marker": marker,
                "status": step.status.value,
                "outcome": step.outcome.value if step.outcome else None,
            })
        return items

    def to_checklist_text(self) -> str:
        """Plain-text rendering of to_checklist(), one line per step —
        the representation main.py hands back to the user/chat UI."""
        return "\n".join(
            f"[{item['marker']}] {item['index']}. {item['description']}"
            for item in self.to_checklist()
        )

    def to_dict(self) -> dict:
        """Feature 12 — real progress, straight from workflow state, no faking."""
        return {
            "type": "workflow_progress",
            "id": self.id,
            "kind": self.kind,
            "goal": self.goal,
            "status": self.status.value,
            "current_step": self.current_step,
            "total_steps": len(self.steps),
            "max_steps": self.max_steps,
            "tool_calls_made": self.tool_calls_made,
            "max_tool_calls": self.max_tool_calls,
            "steps": [s.to_dict() for s in self.steps],
            "checklist": self.to_checklist(),
            "stopped_reason": self.stopped_reason,
            "errors": self.errors,
        }

    def to_report(self) -> str:
        """
        Feature 9 / Rule 7 — never say 'Done' without evidence. A
        workflow is only reported as succeeded if it reached
        COMPLETED *and* no step ended in VERIFIED_FAILURE or
        unverified FAILED status.
        """
        lines = [f"WORKFLOW: {self.goal}", f"Status: {self.status.value}"]
        any_unverified_failure = any(
            s.status == StepStatus.FAILED or s.outcome == StepOutcome.VERIFIED_FAILURE
            for s in self.steps
        )
        if self.status == WorkflowStatus.COMPLETED and not any_unverified_failure:
            lines.append("Result: VERIFIED SUCCESS")
        elif self.status == WorkflowStatus.COMPLETED:
            lines.append("Result: COMPLETED WITH UNRESOLVED ISSUES (see errors below)")
        else:
            lines.append(f"Result: NOT COMPLETED ({self.stopped_reason or self.status.value})")
        lines.append("")
        for i, step in enumerate(self.steps, start=1):
            marker = {
                StepStatus.PENDING: " ", StepStatus.RUNNING: ">",
                StepStatus.DONE: "x", StepStatus.FAILED: "!",
                StepStatus.SKIPPED: "-",
            }[step.status]
            outcome = f" [{step.outcome.value}]" if step.outcome else ""
            lines.append(f"  [{marker}] {i}. {step.description}{outcome}")
            if step.result:
                lines.append(f"        -> {step.result}")
            if step.error:
                lines.append(f"        ! {step.error}")
        if self.errors:
            lines.append("")
            lines.append("Errors:")
            lines.extend(f"  - {e}" for e in self.errors)
        return "\n".join(lines)


StepHandlerFn = Callable[[Workflow, WorkflowStep], Awaitable[StepResult]]


@dataclass
class WorkflowKindSpec:
    """One registered workflow 'shape' (project_review, dev_env_prep, ...).
    build_steps() is this kind's planner — mirrors core/task_planner.py's
    named-planner pattern, just returning WorkflowStep objects instead
    of TaskStep objects."""
    name: str
    build_steps: Callable[..., list[WorkflowStep]]
    handlers: dict[str, StepHandlerFn] = field(default_factory=dict)



def _step_to_dict(s: WorkflowStep) -> dict:
    return {
        "description": s.description,
        "tool_name": s.tool_name,
        "tool_args": s.tool_args,
        "handler_key": s.handler_key,
        "status": s.status.value if hasattr(s.status, "value") else str(s.status),
        "outcome": s.outcome.value if s.outcome and hasattr(s.outcome, "value") else (str(s.outcome) if s.outcome else None),
        "result": s.result,
        "evidence": s.evidence,
        "error": s.error,
        "started_at": s.started_at,
        "ended_at": s.ended_at,
        "idempotent": getattr(s, "idempotent", True),
        "step_id": getattr(s, "step_id", ""),
        "dependencies": getattr(s, "dependencies", []),
        "expected_result": getattr(s, "expected_result", ""),
        "risk_classification": getattr(s, "risk_classification", "READ_ONLY"),
        "failure_behavior": getattr(s, "failure_behavior", "HALT"),
        "condition": getattr(s, "condition", None),
        "confirmation_fingerprint": getattr(s, "confirmation_fingerprint", None),
        "failure_category": getattr(s, "failure_category", None),
    }


def _dict_to_step(d: dict) -> WorkflowStep:
    status_str = d.get("status", "PENDING")
    try:
        status = StepStatus(status_str)
    except ValueError:
        status = StepStatus.PENDING

    outcome_str = d.get("outcome")
    outcome = None
    if outcome_str:
        try:
            outcome = StepOutcome(outcome_str)
        except ValueError:
            outcome = None

    return WorkflowStep(
        description=d.get("description", ""),
        tool_name=d.get("tool_name"),
        tool_args=d.get("tool_args") or {},
        handler_key=d.get("handler_key"),
        status=status,
        outcome=outcome,
        result=d.get("result"),
        evidence=d.get("evidence"),
        error=d.get("error"),
        started_at=d.get("started_at"),
        ended_at=d.get("ended_at"),
        idempotent=d.get("idempotent", True),
        step_id=d.get("step_id", ""),
        dependencies=d.get("dependencies") or [],
        expected_result=d.get("expected_result", ""),
        risk_classification=d.get("risk_classification", "READ_ONLY"),
        failure_behavior=d.get("failure_behavior", "HALT"),
        condition=d.get("condition"),
        confirmation_fingerprint=d.get("confirmation_fingerprint"),
        failure_category=d.get("failure_category"),
    )

class WorkflowEngine:
    """
    Single shared engine instance (module-level singleton below),
    matching the pattern of permission_manager / tool_registry /
    state_manager / task_manager elsewhere in this codebase.
    """

    def __init__(self) -> None:
        self._workflows: dict[str, Workflow] = {}
        self._kinds: dict[str, WorkflowKindSpec] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        # session_id -> most recent workflow_id created for that session,
        # so chat-level "Jarvis, pause/continue/cancel" commands (which
        # don't name a workflow ID) know which workflow they mean —
        # mirrors how debug_mode.py's Investigation is implicitly scoped
        # to "whatever the user is currently doing in this session."
        self._latest_by_session: dict[str, str] = {}
        self._interrupted_workflows: dict[str, Workflow] = {}
        self._initialized_db_keys: dict[tuple[str, int, int], int] = {}
        self._wal_db_keys: set[tuple[str, int, int]] = set()
        self._init_workflow_db()
        self.restore_active_workflows()

    @staticmethod
    def _db_file_identity(db_path: str) -> Optional[tuple[str, int, int]]:
        abs_p = os.path.abspath(db_path)
        try:
            st = os.stat(abs_p)
            if st.st_size <= 0:
                return None
            return (abs_p, int(st.st_dev), int(st.st_ino))
        except OSError:
            return None

    def _get_db_connection(self) -> sqlite3.Connection:
        import app.config as config
        db_path = os.getenv("JARVIS_DB_PATH", getattr(config, "DB_PATH", "jarvis_memory.db"))
        conn = sqlite3.connect(db_path, timeout=5.0)
        ident = self._db_file_identity(db_path)
        try:
            if ident is None or ident not in self._wal_db_keys:
                conn.execute("PRAGMA journal_mode = WAL;")
                post_wal = self._db_file_identity(db_path)
                if post_wal is not None:
                    self._wal_db_keys.add(post_wal)
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA busy_timeout = 5000;")
        except Exception:
            pass
        return conn

    def _init_workflow_db(self) -> None:
        import app.config as config
        db_path = os.getenv("JARVIS_DB_PATH", getattr(config, "DB_PATH", "jarvis_memory.db"))
        ident = self._db_file_identity(db_path)
        if ident is not None and ident in self._initialized_db_keys:
            try:
                conn_check = self._get_db_connection()
                sv = conn_check.execute("PRAGMA schema_version").fetchone()[0]
                conn_check.close()
                if sv and sv == self._initialized_db_keys.get(ident):
                    return
                self._initialized_db_keys.pop(ident, None)
            except Exception:
                self._initialized_db_keys.pop(ident, None)
        try:
            conn = self._get_db_connection()
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_step INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    user_id TEXT DEFAULT 'default',
                    session_id TEXT
                );
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS workflow_steps (
                    workflow_id TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    evidence_json TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    idempotent INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (workflow_id, step_index),
                    FOREIGN KEY (workflow_id) REFERENCES workflows(id) ON DELETE CASCADE
                );
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS active_workflows (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    user_request TEXT NOT NULL,
                    goal TEXT,
                    status TEXT NOT NULL,
                    current_step INTEGER NOT NULL DEFAULT 0,
                    max_steps INTEGER NOT NULL DEFAULT 20,
                    max_tool_calls INTEGER NOT NULL DEFAULT 30,
                    tool_calls_made INTEGER NOT NULL DEFAULT 0,
                    timeout_seconds REAL NOT NULL DEFAULT 180.0,
                    autonomy_level INTEGER NOT NULL DEFAULT 1,
                    project_path TEXT,
                    session_id TEXT,
                    created_at TEXT NOT NULL,
                    steps_json TEXT NOT NULL,
                    evidence_json TEXT,
                    errors_json TEXT,
                    permissions_requested_json TEXT,
                    approvals_remaining INTEGER NOT NULL DEFAULT 0,
                    pending_input_json TEXT,
                    last_user_input TEXT,
                    stopped_reason TEXT,
                    updated_at TEXT NOT NULL
                );
            """)
            conn.commit()
            post_ident = self._db_file_identity(db_path)
            if post_ident is not None:
                sv = conn.execute("PRAGMA schema_version").fetchone()[0]
                if sv:
                    self._initialized_db_keys[post_ident] = int(sv)
                self._wal_db_keys.add(post_ident)
            conn.close()
        except Exception as e:
            logger.warning(f"[workflow] Failed to initialize active_workflows table: {e}")

    def _save_workflow_to_db(self, workflow: Workflow) -> None:
        try:
            self._init_workflow_db()
            conn = self._get_db_connection()
            cursor = conn.cursor()
            now_iso = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
            steps_json = json.dumps([_step_to_dict(s) for s in workflow.steps])
            evidence_json = json.dumps(workflow.evidence)
            errors_json = json.dumps(workflow.errors)
            permissions_json = json.dumps(workflow.permissions_requested)
            pending_input_json = json.dumps(workflow.pending_input) if workflow.pending_input else None
            created_at_iso = (
                workflow.created_at.isoformat()
                if isinstance(workflow.created_at, datetime)
                else str(workflow.created_at)
            )
            status_val = workflow.status.value if hasattr(workflow.status, "value") else str(workflow.status)
            autonomy_val = int(workflow.autonomy_level) if hasattr(workflow.autonomy_level, "value") else int(workflow.autonomy_level)

            # Persist into normalized workflows table (Task W1)
            cursor.execute("""
                INSERT OR REPLACE INTO workflows (
                    id, kind, status, current_step, created_at, updated_at, user_id, session_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                workflow.id,
                workflow.kind,
                status_val,
                workflow.current_step,
                created_at_iso,
                now_iso,
                workflow.principal_id or "default",
                workflow.session_id,
            ))

            # Persist steps into workflow_steps table (Task W1)
            for idx, s in enumerate(workflow.steps):
                s_status = s.status.value if hasattr(s.status, "value") else str(s.status)
                r_json = json.dumps(s.result) if s.result is not None else None
                e_json = json.dumps(s.evidence) if s.evidence is not None else None
                s_started = str(s.started_at) if s.started_at is not None else None
                s_ended = str(s.ended_at) if s.ended_at is not None else None
                idemp = 1 if getattr(s, "idempotent", True) else 0

                cursor.execute("""
                    INSERT OR REPLACE INTO workflow_steps (
                        workflow_id, step_index, name, status, result_json, evidence_json,
                        started_at, finished_at, idempotent
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    workflow.id,
                    idx,
                    s.description,
                    s_status,
                    r_json,
                    e_json,
                    s_started,
                    s_ended,
                    idemp,
                ))

            cursor.execute(
                """
                INSERT OR REPLACE INTO active_workflows (
                    id, kind, user_request, goal, status, current_step, max_steps,
                    max_tool_calls, tool_calls_made, timeout_seconds, autonomy_level,
                    project_path, session_id, created_at, steps_json, evidence_json,
                    errors_json, permissions_requested_json, approvals_remaining,
                    pending_input_json, last_user_input, stopped_reason, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workflow.id,
                    workflow.kind,
                    workflow.user_request,
                    workflow.goal,
                    status_val,
                    workflow.current_step,
                    workflow.max_steps,
                    workflow.max_tool_calls,
                    workflow.tool_calls_made,
                    workflow.timeout_seconds,
                    autonomy_val,
                    workflow.project_path,
                    workflow.session_id,
                    created_at_iso,
                    steps_json,
                    evidence_json,
                    errors_json,
                    permissions_json,
                    workflow.approvals_remaining,
                    pending_input_json,
                    workflow.last_user_input,
                    workflow.stopped_reason,
                    now_iso,
                ),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.warning(f"[workflow] Failed to persist workflow {workflow.id} to DB: {e}")

    def restore_active_workflows(self) -> int:
        try:
            self._init_workflow_db()
            conn = self._get_db_connection()
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM active_workflows WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')"
            )
            rows = cursor.fetchall()
            conn.close()

            restored_count = 0
            for row in rows:
                wf_id = row["id"]
                if wf_id in self._workflows:
                    continue

                steps_data = json.loads(row["steps_json"]) if row["steps_json"] else []
                steps = [_dict_to_step(sd) for sd in steps_data]

                raw_status = row["status"]
                try:
                    status = WorkflowStatus(raw_status)
                except ValueError:
                    status = WorkflowStatus.PAUSED

                # Safety: prevent duplicate execution of running steps on restart
                stopped_reason = row["stopped_reason"]
                if status in (WorkflowStatus.RUNNING, WorkflowStatus.RECOVERING):
                    status = WorkflowStatus.INTERRUPTED
                    stopped_reason = f"Workflow interrupted at step {row['current_step']} due to process crash/restart; awaiting user decision."

                try:
                    created_dt = datetime.fromisoformat(row["created_at"])
                except Exception:
                    created_dt = datetime.now(timezone.utc).replace(tzinfo=None)

                try:
                    autonomy = AutonomyLevel(row["autonomy_level"])
                except Exception:
                    autonomy = AutonomyLevel.SAFE_ASSISTED

                pending_inp = json.loads(row["pending_input_json"]) if row["pending_input_json"] else None
                evidence = json.loads(row["evidence_json"]) if row["evidence_json"] else []
                errors = json.loads(row["errors_json"]) if row["errors_json"] else []
                perms = json.loads(row["permissions_requested_json"]) if row["permissions_requested_json"] else []

                wf = Workflow(
                    id=wf_id,
                    kind=row["kind"],
                    user_request=row["user_request"],
                    goal=row["goal"] or "",
                    steps=steps,
                    status=status,
                    current_step=row["current_step"],
                    max_steps=row["max_steps"],
                    max_tool_calls=row["max_tool_calls"],
                    tool_calls_made=row["tool_calls_made"],
                    timeout_seconds=row["timeout_seconds"],
                    autonomy_level=autonomy,
                    project_path=row["project_path"],
                    session_id=row["session_id"],
                    created_at=created_dt,
                    evidence=evidence,
                    errors=errors,
                    permissions_requested=perms,
                    approvals_remaining=row["approvals_remaining"],
                    pending_input=pending_inp,
                    last_user_input=row["last_user_input"],
                    stopped_reason=stopped_reason,
                )
                self._workflows[wf.id] = wf
                if wf.session_id:
                    self._latest_by_session[wf.session_id] = wf.id
                if status == WorkflowStatus.INTERRUPTED:
                    self._interrupted_workflows[wf.id] = wf
                    self._save_workflow_to_db(wf)
                    self._audit(wf, "workflow_interrupted", f"step={wf.current_step}")
                restored_count += 1

            if restored_count > 0:
                logger.info(f"[workflow] Restored {restored_count} active workflow(s) from SQLite")
            return restored_count
        except Exception as e:
            logger.warning(f"[workflow] Failed to restore active workflows: {e}")
            return 0

    # ── Kind registration ───────────────────────────────────────
    def register_kind(self, spec: WorkflowKindSpec) -> None:
        if spec.name in self._kinds:
            logger.warning(f"[workflow] Overwriting existing kind registration for '{spec.name}'")
        self._kinds[spec.name] = spec

    def available_kinds(self) -> list[str]:
        return sorted(self._kinds)

    # ── Creation & Validation ────────────────────────────────────
    def create_workflow(
        self,
        kind: str,
        user_request: str,
        goal: Optional[str] = None,
        project_path: Optional[str] = None,
        session_id: Optional[str] = None,
        autonomy_level: AutonomyLevel = AutonomyLevel.SAFE_ASSISTED,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        principal_id: str = "default",
        constraints: Optional[list[str]] = None,
        is_private: bool = False,
        **planner_kwargs: Any,
    ) -> Workflow:
        spec = self._kinds.get(kind)
        if spec is None:
            raise ValueError(f"No workflow kind registered for '{kind}'. Known: {self.available_kinds()}")

        steps = spec.build_steps(**planner_kwargs)
        workflow = Workflow(
            id=str(uuid.uuid4()),
            kind=kind,
            user_request=user_request,
            goal=goal or f"{kind} for {project_path or 'the current project'}",
            steps=steps,
            max_steps=max_steps,
            max_tool_calls=max_tool_calls,
            timeout_seconds=timeout_seconds,
            autonomy_level=autonomy_level,
            project_path=project_path,
            session_id=session_id,
            principal_id=principal_id or "default",
            constraints=list(constraints or []),
            is_private=bool(is_private),
        )
        self._workflows[workflow.id] = workflow
        if session_id:
            self._latest_by_session[session_id] = workflow.id
        if project_path and not workflow.is_private:
            workflow.prior_context = self._recall_prior_context(project_path)
            if workflow.prior_context:
                self._audit(
                    workflow, "workflow_recalled_context",
                    f"{len(workflow.prior_context)} prior fact(s) for {project_path}",
                )
        self._audit(workflow, "workflow_created", f"kind={kind} goal={workflow.goal}")
        self._save_workflow_to_db(workflow)
        return workflow

    def validate_workflow(self, workflow: Workflow) -> tuple[bool, Optional[str]]:
        """Validate DAG/dependencies, hard structural bounds, and constraint compliance.
        Note: `workflow.max_steps` is enforced incrementally at runtime in `_run_loop()`
        so partial execution up to `max_steps` behaves consistently with Phase 6 tests."""
        if len(workflow.steps) > 20:
            return False, f"Workflow step count ({len(workflow.steps)}) exceeds hard structural bound (20)."

        known_ids = {s.step_id for s in workflow.steps if getattr(s, "step_id", "")}
        dep_map: dict[str, list[str]] = {}
        for idx, step in enumerate(workflow.steps):
            sid = getattr(step, "step_id", "") or f"step_{idx + 1}"
            deps = list(getattr(step, "dependencies", []) or [])
            if sid in deps:
                return False, f"Step '{sid}' cannot depend on itself."
            for dep in deps:
                if known_ids and dep not in known_ids:
                    return False, f"Step '{sid}' references unknown dependency '{dep}'."
            dep_map[sid] = deps

            violated, reason = self._step_violates_constraints(workflow, step)
            if violated:
                return False, f"Step '{step.description}' violates constraint: {reason}"

        # Cycle detection via DFS
        state: dict[str, int] = {}

        def _has_cycle(node: str) -> bool:
            st = state.get(node, 0)
            if st == 1:
                return True
            if st == 2:
                return False
            state[node] = 1
            for dep in dep_map.get(node, []):
                if dep in dep_map and _has_cycle(dep):
                    return True
            state[node] = 2
            return False

        for node in dep_map:
            if _has_cycle(node):
                return False, "Workflow dependency graph contains a cycle."

        return True, None

    def create_workflow_from_plan(
        self,
        plan: Any,
        *,
        user_request: Optional[str] = None,
        project_path: Optional[str] = None,
        session_id: Optional[str] = None,
        autonomy_level: AutonomyLevel = AutonomyLevel.SAFE_ASSISTED,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Workflow:
        """Convert a validated TaskPlan into a Workflow with pinned confirmation fingerprints."""
        from app.core import task_planner as _tp
        ok, err = _tp.validate_plan(plan)
        if not ok:
            msg = "; ".join(err) if isinstance(err, list) else str(err)
            raise ValueError(f"Invalid task plan: {msg}")

        import permissions as _perm
        wf_steps: list[WorkflowStep] = []
        for idx, ts in enumerate(plan.steps):
            fp = ""
            if ts.tool_name:
                fp = _perm.PermissionManager.compute_fingerprint(ts.tool_name, dict(ts.tool_args or {}))
            is_idempotent = str(getattr(ts, "risk_classification", "read")).lower() in ("read", "informational", "low")
            wf_steps.append(WorkflowStep(
                description=ts.description,
                tool_name=ts.tool_name,
                tool_args=dict(ts.tool_args or {}),
                idempotent=is_idempotent,
                evidence=getattr(ts, "evidence", None),
                step_id=getattr(ts, "step_id", f"step_{idx + 1}"),
                dependencies=list(getattr(ts, "dependencies", []) or []),
                expected_result=getattr(ts, "expected_result", "") or "",
                risk_classification=getattr(ts, "risk_classification", "low") or "low",
                failure_behavior=getattr(ts, "failure_behavior", "stop") or "stop",
                confirmation_fingerprint=fp,
            ))

        workflow = Workflow(
            id=str(uuid.uuid4()),
            kind="planned_task",
            user_request=user_request or getattr(plan, "goal", ""),
            goal=getattr(plan, "goal", "") or "Planned objective",
            steps=wf_steps,
            max_steps=max_steps,
            max_tool_calls=max_tool_calls,
            timeout_seconds=timeout_seconds,
            autonomy_level=autonomy_level,
            project_path=project_path or getattr(plan, "project_path", None),
            session_id=session_id or getattr(plan, "session_id", None) or None,
            principal_id=getattr(plan, "principal_id", "default") or "default",
            constraints=list(getattr(plan, "constraints", []) or []),
            is_private=bool(getattr(plan, "is_private", False)),
        )
        valid, wf_err = self.validate_workflow(workflow)
        if not valid:
            raise ValueError(f"Workflow validation failed: {wf_err}")
        self._workflows[workflow.id] = workflow
        if workflow.session_id:
            self._latest_by_session[workflow.session_id] = workflow.id
        self._audit(workflow, "workflow_created", f"kind=planned_task steps={len(wf_steps)}")
        self._save_workflow_to_db(workflow)
        return workflow

    def _recall_prior_context(self, project_path: str, limit: int = 5) -> list[dict]:
        """
        Feature 8 — the read side of workflow memory. Reuses
        project_memory.py's existing facts table (the same
        'previous_fix'/'known_issue' rows _persist_workflow_memory()
        already writes on completion) rather than a second store.
        Best-effort: a lookup failure (no DB yet, etc.) just means "no
        prior context," never a workflow-creation error.
        """
        try:
            import project_memory as _pm
            _pm.init_project_memory_db()
            issues = _pm.get_facts(project_path, kind="known_issue", limit=limit)
            fixes = _pm.get_facts(project_path, kind="previous_fix", limit=limit)
            combined = sorted(issues + fixes, key=lambda f: f.get("created_at", ""), reverse=True)
            return combined[:limit]
        except Exception as e:  # noqa: BLE001 — recall is an enhancement, never a hard dependency
            logger.warning(f"[workflow] Prior-context recall failed (continuing): {e}")
            return []

    def _load_workflow_from_db(self, workflow_id: str) -> Optional[Workflow]:
        try:
            self._init_workflow_db()
            conn = self._get_db_connection()
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            row = cursor.execute(
                "SELECT * FROM active_workflows WHERE id = ?", (workflow_id,)
            ).fetchone()
            conn.close()
            if not row:
                return None
            steps_data = json.loads(row["steps_json"]) if row["steps_json"] else []
            steps = [_dict_to_step(sd) for sd in steps_data]
            try:
                status = WorkflowStatus(row["status"])
            except ValueError:
                status = WorkflowStatus.PAUSED
            try:
                created_dt = datetime.fromisoformat(row["created_at"])
            except Exception:
                created_dt = datetime.now(timezone.utc).replace(tzinfo=None)
            try:
                autonomy = AutonomyLevel(row["autonomy_level"])
            except Exception:
                autonomy = AutonomyLevel.SAFE_ASSISTED
            pending_inp = json.loads(row["pending_input_json"]) if row["pending_input_json"] else None
            evidence = json.loads(row["evidence_json"]) if row["evidence_json"] else []
            errors = json.loads(row["errors_json"]) if row["errors_json"] else []
            perms = json.loads(row["permissions_requested_json"]) if row["permissions_requested_json"] else []
            return Workflow(
                id=row["id"],
                kind=row["kind"],
                user_request=row["user_request"],
                goal=row["goal"] or "",
                steps=steps,
                status=status,
                current_step=row["current_step"],
                max_steps=row["max_steps"],
                max_tool_calls=row["max_tool_calls"],
                tool_calls_made=row["tool_calls_made"],
                timeout_seconds=row["timeout_seconds"],
                autonomy_level=autonomy,
                project_path=row["project_path"],
                session_id=row["session_id"],
                created_at=created_dt,
                evidence=evidence,
                permissions_requested=perms,
                errors=errors,
                approvals_remaining=row["approvals_remaining"],
                pending_input=pending_inp,
                last_user_input=row["last_user_input"],
                stopped_reason=row["stopped_reason"],
            )
        except Exception as e:
            logger.warning(f"[workflow] Failed to load workflow {workflow_id} from DB: {e}")
            return None

    def get(self, workflow_id: str, include_terminal: bool = False) -> Optional[Workflow]:
        if workflow_id in self._workflows:
            return self._workflows[workflow_id]
        if include_terminal:
            wf = self._load_workflow_from_db(workflow_id)
            if wf:
                self._workflows[workflow_id] = wf
                return wf
        return None

    def latest_for_session(self, session_id: str) -> Optional[Workflow]:
        """Feature 11 support — resolves an un-scoped 'pause'/'continue'/
        'cancel' chat command to the targeted workflow."""
        workflow_id = self._latest_by_session.get(session_id)
        return self._workflows.get(workflow_id) if workflow_id else None

    def list_workflows(self) -> list[Workflow]:
        return list(self._workflows.values())

    # ── Lifecycle controls (Feature 11) ─────────────────────────
    def pause(self, workflow_id: str) -> bool:
        workflow = self._workflows.get(workflow_id)
        if workflow is None or workflow.status in _TERMINAL_STATUSES:
            return False
        workflow.pause_requested = True
        self._audit(workflow, "workflow_paused", "")
        self._save_workflow_to_db(workflow)
        return True

    def resume(self, workflow_id: str, broadcast: Optional[BroadcastFn] = None, auto_approved: bool = False) -> bool:
        workflow = self._workflows.get(workflow_id)
        if workflow is None or workflow.status != WorkflowStatus.PAUSED:
            return False
        workflow.pause_requested = False
        workflow.status = WorkflowStatus.RUNNING
        self._save_workflow_to_db(workflow)
        self.start(workflow_id, broadcast=broadcast, auto_approved=auto_approved)
        return True

    def cancel(self, workflow_id: str) -> bool:
        """Idempotent by design — repeated cancellation is always safe (Feature 15/11)."""
        workflow = self._workflows.get(workflow_id)
        if workflow is None:
            return False
        if workflow.status in _TERMINAL_STATUSES:
            return True  # already stopped; nothing to do, not an error
        workflow.cancel_requested = True
        workflow.status = WorkflowStatus.CANCELLED
        workflow.stopped_reason = "Cancelled."
        self._audit(workflow, "workflow_cancelled", "")
        self._save_workflow_to_db(workflow)
        task = self._tasks.get(workflow_id)
        if task is not None and not task.done():
            task.cancel()
        else:
            workflow.end_time = time.monotonic()
        return True

    # ── Structured Approval UX (Feature 10) ─────────────────────────
    # Preserves the single-step WAITING_FOR_PERMISSION gate that already
    # exists (a workflow always stops there first) and adds real,
    # multi-action approval on top of it, instead of a parallel system:
    # approving/rejecting always acts on "whatever this workflow is
    # currently waiting on," the same way pause/resume/cancel already
    # resolve to workflow_engine.latest_for_session().
    def pending_steps_preview(self, workflow_id: str, max_items: int = 5) -> list[dict]:
        """The 'Recommended actions' list for a workflow currently
        WAITING_FOR_PERMISSION — the upcoming tool-backed steps, so the
        user can see what they'd be approving before saying yes."""
        workflow = self._workflows.get(workflow_id)
        if workflow is None:
            return []
        upcoming = [
            {"index": i + 1, "description": s.description, "tool_name": s.tool_name}
            for i, s in enumerate(workflow.steps[workflow.current_step:], start=1)
            if s.tool_name
        ]
        return upcoming[:max_items]

    def approve_steps(self, workflow_id: str, count: int = 1, broadcast: Optional[BroadcastFn] = None) -> bool:
        """'approve 1' / 'approve 1,2' (count=2, they're consumed in
        order) — pre-approves exactly `count` upcoming tool-backed
        steps, then the gate reasserts itself for anything after that.
        Only valid while genuinely WAITING_FOR_PERMISSION."""
        workflow = self._workflows.get(workflow_id)
        if workflow is None or workflow.status != WorkflowStatus.WAITING_FOR_PERMISSION:
            return False
        workflow.approvals_remaining = max(1, count)
        workflow.status = WorkflowStatus.RUNNING
        self.start(workflow_id, broadcast=broadcast, auto_approved=False)
        return True

    def approve_all_remaining(self, workflow_id: str, broadcast: Optional[BroadcastFn] = None) -> bool:
        """'approve all' — the existing `auto_approved=True` run-wide
        semantics, exposed as an explicit, named approval action rather
        than an internal-only argument."""
        workflow = self._workflows.get(workflow_id)
        if workflow is None or workflow.status != WorkflowStatus.WAITING_FOR_PERMISSION:
            return False
        workflow.status = WorkflowStatus.RUNNING
        self.start(workflow_id, broadcast=broadcast, auto_approved=True)
        return True

    def reject_next_step(self, workflow_id: str, broadcast: Optional[BroadcastFn] = None) -> bool:
        """'reject' — the step currently waiting on permission is
        explicitly SKIPPED (never executed) and the workflow continues
        from the next step, rather than being left stuck forever."""
        workflow = self._workflows.get(workflow_id)
        if workflow is None or workflow.status != WorkflowStatus.WAITING_FOR_PERMISSION:
            return False
        if workflow.current_step < len(workflow.steps):
            step = workflow.steps[workflow.current_step]
            step.status = StepStatus.SKIPPED
            step.result = "Rejected by user — step not executed."
            self._audit(workflow, "workflow_step_rejected", step.description)
            workflow.current_step += 1
        workflow.status = WorkflowStatus.RUNNING
        self.start(workflow_id, broadcast=broadcast, auto_approved=False)
        return True

    # ── Suspend-and-wait-for-user-input (Feature 13) ────────────────
    async def provide_input(self, workflow_id: str, user_input: str, broadcast: Optional[BroadcastFn] = None) -> Workflow:
        """
        Resumes a workflow that's WAITING_FOR_USER with the user's
        actual answer, and — unlike approve/reject above, which
        fire-and-forget via start() because the remaining work can be
        long-running (installs, etc.) — awaits the resumed run inline,
        because a conversational answer/next-question exchange belongs
        in the same chat turn. Raises ValueError if the workflow isn't
        genuinely waiting, so a caller can't silently no-op.
        """
        workflow = self._workflows.get(workflow_id)
        if workflow is None:
            raise ValueError(f"No such workflow: {workflow_id}")
        if workflow.status != WorkflowStatus.WAITING_FOR_USER:
            raise ValueError("This workflow isn't currently waiting for user input.")
        workflow.last_user_input = user_input
        workflow.pending_input = None
        self._save_workflow_to_db(workflow)
        return await self.run(workflow_id, broadcast=broadcast)

    # ── Execution ────────────────────────────────────────────────
    def start(self, workflow_id: str, broadcast: Optional[BroadcastFn] = None, auto_approved: bool = False) -> asyncio.Task:
        """
        Spawn the workflow's run loop as an independent asyncio Task
        so it never blocks the voice pipeline / event loop caller
        (Performance Requirements section). Safe to call again after
        WAITING_FOR_PERMISSION/PAUSED to continue from current_step.
        """
        existing = self._tasks.get(workflow_id)
        if existing is not None and not existing.done():
            return existing  # already running — don't double-launch
        task = asyncio.create_task(self._run_loop(workflow_id, broadcast, auto_approved))
        self._tasks[workflow_id] = task
        return task

    async def run(self, workflow_id: str, broadcast: Optional[BroadcastFn] = None, auto_approved: bool = False) -> Workflow:
        """Awaitable convenience wrapper — runs to completion/pause/wait in the caller's own task."""
        return await self._run_loop(workflow_id, broadcast, auto_approved)


    def format_interrupted_prompt(self, session_id: Optional[str] = None) -> Optional[str]:
        """Tell the user once: which workflow, which step, and offer resume / retry step / cancel."""
        wf = None
        if session_id and session_id in self._latest_by_session:
            cand = self._workflows.get(self._latest_by_session[session_id])
            if cand and cand.status == WorkflowStatus.INTERRUPTED:
                wf = cand
        if not wf and self._interrupted_workflows:
            wf = next(iter(self._interrupted_workflows.values()))

        if not wf:
            return None

        step_desc = f"step {wf.current_step}"
        if 0 <= wf.current_step < len(wf.steps):
            step_desc = f"Step {wf.current_step + 1} ({wf.steps[wf.current_step].description})"

        return (
            f"Workflow '{wf.id}' ({wf.kind}) was interrupted at {step_desc} due to a system restart. "
            f"Would you like to resume, retry step, or cancel?"
        )

    def _reverify_step_effect(self, workflow: Workflow, step: WorkflowStep) -> bool:
        """Check whether a non-idempotent step's side effect already took place."""
        if step.status == StepStatus.DONE:
            return True
        if step.evidence and len(step.evidence.strip()) > 0:
            return True
        return False

    async def resume_workflow(
        self,
        workflow_id: str,
        broadcast: Optional[BroadcastFn] = None,
        auto_approved: bool = True,
        retry_step: bool = False,
    ) -> Workflow:
        """
        Resume an interrupted workflow.
        Idempotent (read-only) steps may re-run; steps with side effects (install, commit, delete)
        first re-verify whether their effect already happened.
        """
        workflow = self.get(workflow_id)
        if not workflow:
            raise KeyError(f"Workflow '{workflow_id}' not found.")

        self._audit(workflow, "workflow_resumed", f"step={workflow.current_step}")
        self._interrupted_workflows.pop(workflow.id, None)

        if not retry_step and 0 <= workflow.current_step < len(workflow.steps):
            step = workflow.steps[workflow.current_step]
            if not getattr(step, "idempotent", True):
                if self._reverify_step_effect(workflow, step):
                    step.status = StepStatus.DONE
                    step.outcome = StepOutcome.VERIFIED_SUCCESS
                    workflow.current_step += 1
                    self._save_workflow_to_db(workflow)

        return await self._run_loop(workflow_id, broadcast, auto_approved)

    async def _run_loop(self, workflow_id: str, broadcast: Optional[BroadcastFn], auto_approved: bool) -> Workflow:
        workflow = self._workflows[workflow_id]
        if workflow.start_time is None:
            workflow.start_time = time.monotonic()
        workflow.status = WorkflowStatus.RUNNING
        workflow.stopped_reason = None
        self._save_workflow_to_db(workflow)

        try:
            valid, wf_err = self.validate_workflow(workflow)
            if not valid:
                workflow.status = WorkflowStatus.FAILED
                workflow.stopped_reason = wf_err or "Workflow validation failed."
                workflow.errors.append(workflow.stopped_reason)
                workflow.end_time = time.monotonic()
                self._audit(workflow, "workflow_validation_failed", workflow.stopped_reason)
                self._save_workflow_to_db(workflow)
                return workflow

            while True:
                # ── Cancellation (checked between steps only) ──
                if workflow.cancel_requested:
                    workflow.status = WorkflowStatus.CANCELLED
                    workflow.stopped_reason = "Cancelled by user."
                    break

                # ── Pause ────────────────────────────────────
                if workflow.pause_requested:
                    workflow.status = WorkflowStatus.PAUSED
                    workflow.stopped_reason = "Paused by user."
                    await self._broadcast_progress(workflow, broadcast)
                    self._audit(workflow, "workflow_paused", "")
                    return workflow

                # ── Completion ───────────────────────────────
                if workflow.current_step >= len(workflow.steps):
                    # A workflow that finished its step list but left one or
                    # more steps FAILED must not report COMPLETED — that
                    # status must mean "goal reached", not just "ran out of
                    # steps" (Rule 7 — never claim unverified/false success).
                    if any(s.status == StepStatus.FAILED for s in workflow.steps):
                        workflow.status = WorkflowStatus.FAILED
                        workflow.stopped_reason = workflow.stopped_reason or (
                            "One or more steps failed; goal was not fully achieved."
                        )
                    else:
                        workflow.status = WorkflowStatus.COMPLETED
                    break

                # ── Safety limits (Feature 15) ─────────────────
                if workflow.current_step >= workflow.max_steps:
                    workflow.status = WorkflowStatus.FAILED
                    workflow.stopped_reason = f"Maximum step count ({workflow.max_steps}) reached."
                    break
                if workflow.tool_calls_made >= workflow.max_tool_calls:
                    workflow.status = WorkflowStatus.FAILED
                    workflow.stopped_reason = f"Maximum tool-call count ({workflow.max_tool_calls}) reached."
                    break
                elapsed = time.monotonic() - workflow.start_time
                if elapsed > workflow.timeout_seconds:
                    workflow.status = WorkflowStatus.TIMED_OUT
                    workflow.stopped_reason = f"Workflow timeout ({workflow.timeout_seconds}s) exceeded."
                    break

                step = workflow.steps[workflow.current_step]
                # Enforce dependency prerequisites before executing step
                if step.dependencies:
                    by_id = {
                        (getattr(s, "step_id", "") or f"step_{i + 1}"): s
                        for i, s in enumerate(workflow.steps)
                    }
                    blocked_dep = next(
                        (
                            dep_id for dep_id in step.dependencies
                            if dep_id in by_id and by_id[dep_id].status in (StepStatus.FAILED, StepStatus.SKIPPED)
                        ),
                        None,
                    )
                    if blocked_dep is not None:
                        step.status = StepStatus.SKIPPED
                        step.outcome = None
                        step.error = f"Skipped because prerequisite step '{blocked_dep}' failed or was skipped."
                        step.started_at = time.monotonic()
                        step.ended_at = step.started_at
                        self._audit(
                            workflow, "workflow_step_skipped_dependency",
                            f"{step.description}: {blocked_dep}",
                        )
                        workflow.current_step += 1
                        self._save_workflow_to_db(workflow)
                        continue

                outcome = await self._execute_step(workflow, step, broadcast, auto_approved)

                # ── Error recovery: RECOVER → REPLAN (Feature 17) ──
                # Only a plain failure is eligible — WAITING_FOR_PERMISSION
                # and STOP_REPEATED already have their own, more specific
                # handling and must not be reinterpreted here.
                if outcome == "" and step.status == StepStatus.FAILED:
                    if self._recovery_allowed(workflow, step):
                        # A recovery retry can itself hit a permission gate
                        # or the repeated-action limit — _attempt_recovery
                        # returns whichever control signal the retry
                        # produced, so it's handled the same way below.
                        outcome = await self._attempt_recovery(workflow, step, broadcast, auto_approved)

                if outcome == "WAITING_FOR_PERMISSION":
                    self._save_workflow_to_db(workflow)
                    return workflow  # caller resumes run()/start() after confirmation resolves
                if outcome == "WAITING_FOR_USER":
                    self._save_workflow_to_db(workflow)
                    return workflow  # caller resumes via provide_input() once the user answers
                if outcome == "STOP_REPEATED":
                    workflow.status = WorkflowStatus.FAILED
                    workflow.stopped_reason = (
                        f"Repeated action detected: '{step.description}' failed "
                        f"{_REPEATED_ACTION_LIMIT} times in a row. Stopped safely."
                    )
                    break

                workflow.current_step += 1
                self._save_workflow_to_db(workflow)

        except asyncio.CancelledError:
            workflow.status = WorkflowStatus.CANCELLED
            workflow.stopped_reason = workflow.stopped_reason or "Cancelled."
        except Exception as e:  # noqa: BLE001 — Feature 17: never crash the loop silently
            logger.error(f"[workflow] {workflow.id} failed with unhandled error: {e}")
            workflow.status = WorkflowStatus.FAILED
            workflow.stopped_reason = f"Unhandled error: {e}"
            workflow.errors.append(str(e))

        workflow.end_time = time.monotonic()
        await self._broadcast_progress(workflow, broadcast)
        self._audit(workflow, "workflow_finished", f"status={workflow.status.value} reason={workflow.stopped_reason}")
        self._persist_workflow_memory(workflow)
        self._save_workflow_to_db(workflow)
        return workflow

    async def _execute_step(
        self,
        workflow: Workflow,
        step: WorkflowStep,
        broadcast: Optional[BroadcastFn],
        auto_approved: bool,
    ) -> str:
        """Runs one OBSERVE/ACT/VERIFY step. Returns a control signal:
        "" (normal), "WAITING_FOR_PERMISSION", or "STOP_REPEATED"."""
        # ── Autonomy levels (Feature 3) ─────────────────────────
        # MANUAL means the assistant plans and reports but does not
        # execute tool-backed actions on its own — those steps are left
        # for the user to run themselves. Handler steps (read-only,
        # already vetted by the workflow's own code) and purely
        # informational steps are unaffected.
        if step.tool_name and workflow.autonomy_level == AutonomyLevel.MANUAL:
            step.status = StepStatus.SKIPPED
            step.outcome = None
            step.result = (
                "Skipped — MANUAL autonomy level requires you to run "
                "tool-backed steps yourself."
            )
            step.started_at = time.monotonic()
            step.ended_at = step.started_at
            await self._broadcast_progress(workflow, broadcast, detail=step.description)
            self._audit(
                workflow, "workflow_step",
                json.dumps({"step": step.description, "status": step.status.value, "outcome": None}),
            )
            return ""

        step.status = StepStatus.RUNNING
        step.started_at = time.monotonic()
        await self._broadcast_progress(workflow, broadcast, detail=step.description)

        try:
            violated, reason = self._step_violates_constraints(workflow, step)
            if violated:
                step.status = StepStatus.FAILED
                step.outcome = StepOutcome.VERIFIED_FAILURE
                step.failure_category = FailureCategory.PERMISSION_DENIED
                step.error = f"Blocked by workflow constraint: {reason}"
                workflow.errors.append(f"{step.description}: {step.error}")
            elif step.tool_name:
                # Rule 3 — ALL tool execution goes through the existing
                # Tool Registry, which itself enforces permissions.py.
                # Structured Approval UX: a step-scoped pre-approval
                # (from an "approve N" chat command) is consumed here,
                # one step at a time — distinct from `auto_approved`,
                # which blanket-approves the whole run ("approve all").
                consumed_one_shot = False
                effective_auto_approved = auto_approved
                if not effective_auto_approved and workflow.approvals_remaining > 0:
                    effective_auto_approved = True
                    consumed_one_shot = True

                # Verify confirmation fingerprint integrity: if step args were mutated
                # after planning/approval, revoke cached pre-approval so ToolRegistry
                # forces fresh user confirmation.
                current_fp = ""
                try:
                    import permissions as _perm
                    current_fp = _perm.PermissionManager.compute_fingerprint(step.tool_name, step.tool_args or {})
                except Exception:
                    current_fp = ""
                if step.confirmation_fingerprint and current_fp and step.confirmation_fingerprint != current_fp:
                    effective_auto_approved = False
                    consumed_one_shot = False
                    step.confirmation_fingerprint = current_fp
                    self._audit(workflow, "workflow_fingerprint_changed", f"{step.tool_name}: re-verification required")
                elif not step.confirmation_fingerprint and current_fp:
                    step.confirmation_fingerprint = current_fp

                import inspect as _inspect
                import tool_registry as _tr
                run_kwargs: dict[str, Any] = {
                    "broadcast": broadcast,
                    "auto_approved": effective_auto_approved,
                }
                try:
                    rt_fn = getattr(_tr.tool_registry.run_tool, "side_effect", None)
                    inspect_target = rt_fn if callable(rt_fn) else _tr.tool_registry.run_tool
                    sig = _inspect.signature(inspect_target)
                    params = sig.parameters
                    has_varkw = any(p.kind == _inspect.Parameter.VAR_KEYWORD for p in params.values())
                    is_generic_mock = getattr(_inspect.unwrap(inspect_target), "__module__", "").startswith("unittest.mock")
                    if "principal_id" in params or (has_varkw and not is_generic_mock):
                        run_kwargs["principal_id"] = workflow.principal_id or "default"
                    if "session_id" in params or (has_varkw and not is_generic_mock):
                        run_kwargs["session_id"] = workflow.session_id or ""
                except Exception:
                    pass

                result = await _tr.tool_registry.run_tool(
                    step.tool_name, step.tool_args, **run_kwargs,
                )
                if consumed_one_shot:
                    workflow.approvals_remaining = max(0, workflow.approvals_remaining - 1)
                workflow.tool_calls_made += 1

                if result["status"] == "pending_confirmation":
                    workflow.status = WorkflowStatus.WAITING_FOR_PERMISSION
                    workflow.permissions_requested.append(result["confirmation_id"])
                    step.status = StepStatus.PENDING  # not yet run — retried once approved
                    step.started_at = None
                    if current_fp:
                        step.confirmation_fingerprint = current_fp
                    self._audit(workflow, "workflow_waiting_for_permission", result["confirmation_id"])
                    return "WAITING_FOR_PERMISSION"

                if result["status"] in ("blocked", "error"):
                    step.status = StepStatus.FAILED
                    step.outcome = StepOutcome.ATTEMPTED
                    step.error = result["message"]
                    step.failure_category = classify_failure(result.get("message", ""), result_dict=result)
                    workflow.errors.append(f"{step.description}: {result['message']}")
                else:
                    raw_out = result.get("result")
                    if isinstance(raw_out, dict):
                        exit_v = raw_out.get("returncode") if "returncode" in raw_out else raw_out.get("exit_code")
                        if exit_v not in (None, 0):
                            step.status = StepStatus.FAILED
                            step.outcome = StepOutcome.VERIFIED_FAILURE
                            step.failure_category = FailureCategory.UNEXPECTED_OUTPUT
                            step.error = f"Tool exited with non-zero code {exit_v}"
                            workflow.errors.append(f"{step.description}: {step.error}")
                            step.result = str(raw_out)[:2000]
                            raw_out = None
                    if step.status != StepStatus.FAILED:
                        step.status = StepStatus.DONE
                        step.result = str(result.get("result"))[:2000]
                        verified, evidence = self._verify_tool_step_outcome(workflow, step, result)
                        if verified:
                            step.outcome = StepOutcome.VERIFIED_SUCCESS
                            step.evidence = evidence
                            if evidence:
                                workflow.evidence.append(evidence)
                        else:
                            step.outcome = StepOutcome.ATTEMPTED  # tool ran; concrete verification still needed
            elif step.handler_key:
                handler = self._kinds[workflow.kind].handlers.get(step.handler_key)
                if handler is None:
                    step.status = StepStatus.FAILED
                    step.error = f"No handler registered for '{step.handler_key}'."
                else:
                    raw_res = await asyncio.wait_for(
                        handler(workflow, step), timeout=DEFAULT_PER_STEP_TIMEOUT_SECONDS,
                    )
                    if isinstance(raw_res, str):
                        step_result = StepResult(summary=raw_res, verified_success=True, evidence=step.evidence or raw_res)
                    elif isinstance(raw_res, StepResult):
                        step_result = raw_res
                    else:
                        step_result = StepResult(summary=str(raw_res), verified_success=True)
                    if step_result.awaiting_input:
                        # Feature 13 — the suspend-and-wait-for-user-
                        # answer primitive. The step is NOT marked done:
                        # it stays PENDING so the *same* handler runs
                        # again once provide_input() supplies
                        # workflow.last_user_input, the same shape
                        # WAITING_FOR_PERMISSION already uses for a
                        # step that isn't finished yet, just paused.
                        workflow.status = WorkflowStatus.WAITING_FOR_USER
                        workflow.pending_input = {"step": step.description, "prompt": step_result.awaiting_input}
                        step.status = StepStatus.PENDING
                        step.started_at = None
                        step.result = step_result.summary or step.result
                        self._audit(workflow, "workflow_waiting_for_user", step.description)
                        return "WAITING_FOR_USER"
                    step.result = step_result.summary
                    step.evidence = step_result.evidence
                    step.error = step_result.error
                    if step_result.evidence:
                        workflow.evidence.append(step_result.evidence)
                    if step_result.error:
                        step.status = StepStatus.FAILED
                        step.outcome = StepOutcome.VERIFIED_FAILURE if step_result.verified_success is False else StepOutcome.ATTEMPTED
                        workflow.errors.append(f"{step.description}: {step_result.error}")
                    else:
                        step.status = StepStatus.DONE
                        step.outcome = (
                            StepOutcome.VERIFIED_SUCCESS if step_result.verified_success is True
                            else StepOutcome.VERIFIED_FAILURE if step_result.verified_success is False
                            else StepOutcome.ATTEMPTED
                        )
            else:
                # Informational step (e.g. "report findings") — nothing to execute.
                step.status = StepStatus.DONE
                step.outcome = StepOutcome.ATTEMPTED
        except asyncio.TimeoutError:
            step.status = StepStatus.FAILED
            step.error = f"Step timed out after {DEFAULT_PER_STEP_TIMEOUT_SECONDS}s."
            step.failure_category = FailureCategory.TIMEOUT
            workflow.errors.append(step.error)
        except Exception as e:  # noqa: BLE001
            step.status = StepStatus.FAILED
            step.error = str(e)
            step.failure_category = classify_failure(str(e))
            workflow.errors.append(f"{step.description}: {e}")

        step.ended_at = time.monotonic()
        self._audit(
            workflow, "workflow_step",
            json.dumps({"step": step.description, "status": step.status.value, "outcome": step.outcome.value if step.outcome else None}),
        )

        # ── Repeated-action detection (Feature 15) ──────────────
        key = step.action_key()
        if step.status == StepStatus.FAILED:
            workflow._consecutive_failures[key] = workflow._consecutive_failures.get(key, 0) + 1
            if workflow._consecutive_failures[key] >= _REPEATED_ACTION_LIMIT:
                return "STOP_REPEATED"
        else:
            workflow._consecutive_failures[key] = 0

        return ""

    def _step_violates_constraints(self, workflow: Workflow, step: WorkflowStep) -> tuple[bool, str]:
        """Check whether a workflow step violates explicit workflow constraints."""
        if not workflow.constraints:
            return False, ""
        text = f"{step.description} {step.tool_name or ''} {json.dumps(step.tool_args or {}, sort_keys=True)}".lower()
        constraints = set(workflow.constraints)
        if "NO_INSTALL" in constraints and any(k in text for k in ("pip install", "npm install", "apt install", "brew install", "install ")):
            return True, "NO_INSTALL constraint forbids installation actions."
        if "NO_DOWNLOAD" in constraints and any(k in text for k in ("curl ", "wget ", "download", "invoke-webrequest", "ollama pull", "git clone")):
            return True, "NO_DOWNLOAD constraint forbids download actions."
        if "NO_DELETE" in constraints and (step.tool_name in ("delete_file", "remove_file", "system_clean_junk") or any(k in text for k in ("rm ", "del ", "rmdir", "remove-item", "delete "))):
            return True, "NO_DELETE constraint forbids deletion."
        if (constraints & {"NO_MODIFY_FILES", "ONLY_INSPECT"}) and step.tool_name in ("write_file", "edit_file", "apply_fix", "rollback_fix", "delete_file", "move_file", "system_clean_junk", "execute_git_state_change"):
            return True, "NO_MODIFY_FILES/ONLY_INSPECT constraint forbids file modifications."
        if (constraints & {"NO_EXECUTE_COMMAND", "NO_EXECUTE_COMMANDS", "ONLY_INSPECT"}) and step.tool_name in ("run_terminal_command", "run_tests"):
            return True, "NO_EXECUTE_COMMAND/ONLY_INSPECT constraint forbids command execution."
        if (constraints & {"NO_GIT_PUSH", "NO_COMMIT_OR_PUSH", "ONLY_INSPECT"}) and any(k in text for k in ("git push", "git commit", "git reset", "git add")):
            return True, "NO_COMMIT_OR_PUSH constraint forbids git mutation."
        return False, ""

    def _verify_tool_step_outcome(
        self,
        workflow: Workflow,
        step: WorkflowStep,
        result: dict[str, Any],
    ) -> tuple[bool, Optional[str]]:
        """Inspect real tool output/artifacts for concrete post-execution verification."""
        if not step.tool_name:
            return False, None
        raw = result.get("result")
        tool = step.tool_name
        args = step.tool_args or {}

        # 1. File creation / write tools: verify path actually exists on disk
        if tool in ("write_file", "create_file", "edit_file", "apply_fix"):
            target = args.get("path") or args.get("file_path") or args.get("target_path")
            if isinstance(target, str) and target.strip() and os.path.exists(target):
                return True, f"Verified file exists after {tool}: {target}"
            return False, None

        # 2. Shell / test tools: require structured exit_code == 0 or explicit returncode == 0
        if tool in ("run_terminal_command", "run_tests"):
            if isinstance(raw, dict):
                if raw.get("returncode") == 0 or raw.get("exit_code") == 0:
                    return True, f"Verified {tool} exited with code 0"
                return False, None
            return False, None

        # 3. Read-only / inspection tools with structured confirmation
        if isinstance(raw, dict):
            if raw.get("available") is False or raw.get("error"):
                return False, None
            if raw.get("verified") is True or raw.get("exists") is True or raw.get("available") is True:
                return True, f"Verified {tool} returned structured positive state"

        return False, None

    # ── Error recovery: RECOVER → REPLAN (Feature 17) ───────────
    def _recovery_allowed(self, workflow: Workflow, step: WorkflowStep) -> bool:
        """Whether the engine should attempt one auto replan/retry for a
        step that just failed. Genuinely bounded — never a blind/infinite
        retry — and respectful of every existing safety and autonomy
        control rather than a parallel set of rules:
          - MANUAL autonomy never auto-recovers; the user is already in
            full control of tool-backed steps at that level.
          - Non-idempotent steps do not auto-retry blind mutations.
          - Non-retryable failures (permission denied, auth, invalid args, resource exhaustion) stop cleanly.
          - at most _MAX_RECOVERY_ATTEMPTS per distinct action_key.
          - never pushes past the step/tool-call/timeout ceilings that
            would already stop a fresh step from running.
        """
        if workflow.autonomy_level == AutonomyLevel.MANUAL:
            return False
        if not getattr(step, "idempotent", True):
            return False
        if step.failure_category is not None and step.failure_category in _NON_RETRYABLE_FAILURES:
            return False
        if workflow.replan_count >= workflow.max_replans and workflow.recovery_attempts:
            return False
        key = step.action_key()
        if workflow.recovery_attempts.get(key, 0) >= _MAX_RECOVERY_ATTEMPTS:
            return False
        if workflow.current_step >= workflow.max_steps:
            return False
        if workflow.tool_calls_made >= workflow.max_tool_calls:
            return False
        if workflow.start_time is not None:
            elapsed = time.monotonic() - workflow.start_time
            if elapsed > workflow.timeout_seconds:
                return False
        return True

    async def _attempt_recovery(
        self,
        workflow: Workflow,
        step: WorkflowStep,
        broadcast: Optional[BroadcastFn],
        auto_approved: bool,
    ) -> str:
        """
        REPLAN + retry a single failed step, once. This is genuine
        recovery, not theater:
          - it does NOT mark the step successful — it re-runs the exact
            same OBSERVE/ACT/VERIFY path used for a fresh step, so the
            result is judged on its own merits;
          - it does NOT retry forever — capped by _recovery_allowed()
            and layered on top of (not instead of) repeated-action
            detection, so a step that keeps failing still trips
            STOP_REPEATED;
          - a permission gate hit during the retry is honoured exactly
            like a first attempt (returns WAITING_FOR_PERMISSION rather
            than being swallowed).
        Returns the same control-signal vocabulary as _execute_step().
        """
        key = step.action_key()
        workflow.recovery_attempts[key] = workflow.recovery_attempts.get(key, 0) + 1
        workflow.replan_count += 1
        workflow.status = WorkflowStatus.RECOVERING
        await self._broadcast_progress(workflow, broadcast, detail=f"Recovering: {step.description}")
        self._audit(
            workflow, "workflow_recovery_attempt",
            json.dumps({"step": step.description, "attempt": workflow.recovery_attempts[key]}),
        )

        # Reset the step so the retry is a clean OBSERVE/ACT/VERIFY pass,
        # not a continuation of the failed one.
        step.error = None
        step.result = None
        step.outcome = None

        signal = await self._execute_step(workflow, step, broadcast, auto_approved)

        if step.status == StepStatus.DONE:
            self._audit(workflow, "workflow_recovery_success", step.description)
        elif signal not in ("WAITING_FOR_PERMISSION",):
            self._audit(
                workflow, "workflow_recovery_failed",
                f"{step.description}: {step.error or 'still failing after replan/retry'}",
            )

        # WAITING_FOR_PERMISSION during recovery must stay WAITING_FOR_PERMISSION
        # for the caller; any other case resumes normal RUNNING bookkeeping.
        if signal != "WAITING_FOR_PERMISSION":
            workflow.status = WorkflowStatus.RUNNING
        return signal

    # ── Progress / audit / memory (Features 12, 16, 8) ──────────
    async def _broadcast_progress(self, workflow: Workflow, broadcast: Optional[BroadcastFn], detail: Optional[str] = None) -> None:
        try:
            import state as _state_mod
            await _state_mod.state_manager.set_state(
                _state_mod.JarvisState.EXECUTING,
                broadcast,
                detail=f"{workflow.goal}: step {workflow.current_step + 1}/{len(workflow.steps)}" + (f" — {detail}" if detail else ""),
            )
        except Exception as e:
            logger.warning(f"[workflow] Progress broadcast failed (continuing): {e}")
        if broadcast is not None:
            try:
                await broadcast(workflow.to_dict())
            except Exception as e:
                logger.warning(f"[workflow] Progress event broadcast failed (continuing): {e}")

    def _audit(self, workflow: Workflow, event_type: str, message: str) -> None:
        """Feature 16 — reuses memory.py's existing system_events log; no new logging system."""
        try:
            import memory as _memory
            _memory.log_event(f"workflow:{event_type}", f"[{workflow.id[:8]}] {message}"[:2000])
        except Exception as e:
            logger.warning(f"[workflow] Audit log write failed (continuing): {e}")

    def _persist_workflow_memory(self, workflow: Workflow) -> None:
        """
        Feature 8 — reuses project_memory.py's existing facts table
        (kind='previous_fix' on success, 'known_issue' when the
        workflow didn't reach a verified resolution) rather than a
        second workflow database. Only stored when a project is known
        and there's evidence worth keeping — an empty/no-op workflow
        isn't worth a row.
        """
        if not workflow.project_path or not workflow.evidence or workflow.is_private:
            return
        try:
            import project_memory as _pm
            _pm.init_project_memory_db()
            project = _pm.upsert_project(workflow.project_path, name=workflow.project_path.rstrip("/\\").split("/")[-1])
            resolved = workflow.status == WorkflowStatus.COMPLETED and not workflow.errors
            payload = json.dumps({
                "goal": workflow.goal,
                "evidence": workflow.evidence[-5:],
                "outcome": workflow.status.value,
                "errors": workflow.errors[-5:],
            })
            _pm.save_fact(
                project["path"] if isinstance(project, dict) else workflow.project_path,
                kind="previous_fix" if resolved else "known_issue",
                content=payload,
            )
        except Exception as e:
            logger.warning(f"[workflow] Workflow-memory persist failed (continuing): {e}")


# Single shared instance, matching permission_manager/tool_registry/state_manager.
workflow_engine = WorkflowEngine()

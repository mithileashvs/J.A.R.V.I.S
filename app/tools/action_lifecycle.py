"""
JARVIS Action Lifecycle and Execution State Machine (Phase 4).

Tracks formal action states, guarantees idempotency for state-changing operations,
enforces audit logging with sensitive data redaction, and prevents duplicate executions.
"""

import copy
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

import re

logger = logging.getLogger("jarvis-action-lifecycle")

SENSITIVE_KEYS = {
    "password", "secret", "token", "api_key", "apikey", "authorization",
    "bearer", "key", "credential", "auth", "private_key", "pin", "access_token",
    "refresh_token", "client_secret"
}

_SENSITIVE_STRING_PATTERNS = [
    re.compile(r"\b(sk-[a-zA-Z0-9_\-]{8,})\b"),
    re.compile(r"((?:password|secret_token|secret|api_key|apikey)\s*(?:[:=]|\bis\b|\s)\s*)([^\s,;]+)", re.IGNORECASE),
    re.compile(r"\b(bearer\s+[a-zA-Z0-9_\-\.]{10,})\b", re.IGNORECASE),
]


def redact_sensitive_data(data: Any) -> Any:
    """Recursively redacts sensitive values matching security keys and credential string patterns."""
    if isinstance(data, dict):
        cleaned = {}
        for k, v in data.items():
            k_lower = str(k).lower()
            if any(s in k_lower for s in SENSITIVE_KEYS):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_sensitive_data(v)
        return cleaned
    elif isinstance(data, list):
        return [redact_sensitive_data(item) for item in data]
    elif isinstance(data, tuple):
        return tuple(redact_sensitive_data(item) for item in data)
    elif isinstance(data, str):
        cleaned_str = data
        for pat in _SENSITIVE_STRING_PATTERNS:
            if pat.groups == 2:
                cleaned_str = pat.sub(r"\1[REDACTED]", cleaned_str)
            else:
                cleaned_str = pat.sub("[REDACTED]", cleaned_str)
        return cleaned_str
    return data


class ActionState(str, Enum):
    PROPOSED = "PROPOSED"
    RECEIVED = "RECEIVED"  # backward compatible alias
    VALIDATED = "VALIDATED"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    AUTHORIZED = "AUTHORIZED"
    EXECUTING = "EXECUTING"
    RUNNING = "RUNNING"  # alias to EXECUTING
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    REJECTED = "REJECTED"
    ROLLED_BACK = "ROLLED_BACK"


_TERMINAL_STATES = {
    ActionState.SUCCEEDED,
    ActionState.FAILED,
    ActionState.CANCELLED,
    ActionState.TIMED_OUT,
    ActionState.REJECTED,
    ActionState.ROLLED_BACK,
}


@dataclass
class ActionRecord:
    action_id: str
    tool_name: str
    args: dict
    sanitized_args: dict
    state: ActionState
    created_at: float
    updated_at: float
    operation_id: Optional[str] = None
    confirmation_id: Optional[str] = None
    principal_id: str = ""
    session_id: str = ""
    result: Optional[Any] = None
    error: Optional[str] = None
    verification_status: str = "UNVERIFIED"
    verification_evidence: Optional[str] = None
    execution_time_ms: float = 0.0
    history: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "action_id": self.action_id,
            "operation_id": self.operation_id,
            "tool_name": self.tool_name,
            "state": self.state.value,
            "principal_id": self.principal_id,
            "session_id": self.session_id,
            "sanitized_args": self.sanitized_args,
            "created_at": datetime.fromtimestamp(self.created_at, timezone.utc).isoformat(),
            "updated_at": datetime.fromtimestamp(self.updated_at, timezone.utc).isoformat(),
            "confirmation_id": self.confirmation_id,
            "execution_time_ms": round(self.execution_time_ms, 2),
            "result": redact_sensitive_data(self.result) if self.result is not None else None,
            "error": self.error,
            "verification_status": self.verification_status,
            "verification_evidence": self.verification_evidence,
            "history": self.history,
        }


class ActionLifecycleManager:
    """
    Manages action states, atomic transitions, idempotency deduplication,
    and scoped audit trails with strict validation and replay prevention.
    """

    def __init__(self, history_limit: int = 1000) -> None:
        self._actions: dict[str, ActionRecord] = {}
        self._by_operation_id: dict[str, str] = {}  # operation_id -> action_id
        self._by_confirmation_id: dict[str, str] = {}  # confirmation_id -> action_id
        self._history_limit = history_limit
        self._audit_log: list[dict] = []
        self._lock = threading.Lock()

    def create_action(
        self,
        tool_name: str,
        args: dict,
        operation_id: Optional[str] = None,
        principal_id: str = "",
        session_id: str = "",
    ) -> ActionRecord:
        with self._lock:
            now = time.time()
            action_id = str(uuid.uuid4())
            sanitized = redact_sensitive_data(copy.deepcopy(args)) if isinstance(args, dict) else {}

            record = ActionRecord(
                action_id=action_id,
                operation_id=operation_id,
                tool_name=tool_name,
                args=args,
                sanitized_args=sanitized,
                state=ActionState.RECEIVED,
                created_at=now,
                updated_at=now,
                principal_id=principal_id,
                session_id=session_id,
                history=[{
                    "state": ActionState.RECEIVED.value,
                    "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                    "detail": f"Action received for {tool_name}",
                }],
            )

            self._actions[action_id] = record
            if operation_id:
                self._by_operation_id[operation_id] = action_id

            logger.debug(f"[action-lifecycle] Action created: {action_id} (tool: {tool_name}, op: {operation_id})")
            return record

    def transition(
        self,
        action_id: str,
        new_state: ActionState,
        detail: str = "",
        result: Any = None,
        error: Optional[str] = None,
        confirmation_id: Optional[str] = None,
        verification_status: Optional[str] = None,
        verification_evidence: Optional[str] = None,
    ) -> ActionRecord:
        with self._lock:
            record = self._actions.get(action_id)
            if not record:
                raise KeyError(f"Action '{action_id}' not found")

            old_state = record.state

            # Reject invalid transitions from terminal states (replay prevention)
            if old_state in _TERMINAL_STATES:
                # Only ROLLED_BACK is permitted from SUCCEEDED or FAILED
                if old_state in (ActionState.SUCCEEDED, ActionState.FAILED) and new_state == ActionState.ROLLED_BACK:
                    pass
                else:
                    msg = (
                        f"Invalid state transition: Action '{action_id}' is already in terminal state "
                        f"'{old_state.value}' and cannot transition to '{new_state.value}'."
                    )
                    logger.warning(f"[action-lifecycle] {msg}")
                    raise ValueError(msg)

            now = time.time()
            record.state = new_state
            record.updated_at = now

            if confirmation_id:
                record.confirmation_id = confirmation_id
                self._by_confirmation_id[confirmation_id] = action_id

            if result is not None:
                record.result = result
            if error is not None:
                record.error = error
            if verification_status is not None:
                record.verification_status = verification_status
            if verification_evidence is not None:
                record.verification_evidence = verification_evidence

            if new_state in (ActionState.SUCCEEDED, ActionState.FAILED, ActionState.TIMED_OUT, ActionState.CANCELLED, ActionState.REJECTED, ActionState.ROLLED_BACK):
                record.execution_time_ms = (now - record.created_at) * 1000.0

            transition_entry = {
                "from_state": old_state.value,
                "to_state": new_state.value,
                "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                "detail": detail,
            }
            record.history.append(transition_entry)

            # Terminal state logging
            if new_state in (ActionState.SUCCEEDED, ActionState.FAILED, ActionState.TIMED_OUT, ActionState.CANCELLED, ActionState.REJECTED, ActionState.ROLLED_BACK):
                audit_entry = {
                    "action_id": record.action_id,
                    "operation_id": record.operation_id,
                    "tool_name": record.tool_name,
                    "principal_id": record.principal_id,
                    "session_id": record.session_id,
                    "sanitized_args": record.sanitized_args,
                    "terminal_state": new_state.value,
                    "execution_time_ms": round(record.execution_time_ms, 2),
                    "timestamp": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                    "error": record.error,
                    "rollback_available": bool(new_state in (ActionState.SUCCEEDED, ActionState.FAILED) and "file" in record.tool_name),
                }
                self._audit_log.append(audit_entry)
                if len(self._audit_log) > self._history_limit:
                    self._audit_log.pop(0)

                logger.info(
                    f"[action-lifecycle] Audit: {record.action_id} ({record.tool_name}) "
                    f"reached {new_state.value} in {record.execution_time_ms:.1f}ms. Error: {record.error}"
                )

            return record

    def get_action(self, action_id: str) -> Optional[ActionRecord]:
        with self._lock:
            return self._actions.get(action_id)

    def get_by_operation_id(self, operation_id: str) -> Optional[ActionRecord]:
        with self._lock:
            action_id = self._by_operation_id.get(operation_id)
            if action_id:
                return self._actions.get(action_id)
            return None

    def get_by_confirmation_id(self, confirmation_id: str) -> Optional[ActionRecord]:
        with self._lock:
            action_id = self._by_confirmation_id.get(confirmation_id)
            if action_id:
                return self._actions.get(action_id)
            return None

    def check_idempotency(self, operation_id: Optional[str]) -> Optional[ActionRecord]:
        """
        If an operation_id is provided, check if it already exists.
        Returns the existing record if found.
        """
        if not operation_id:
            return None
        return self.get_by_operation_id(operation_id)

    def get_audit_trail(
        self,
        limit: int = 50,
        tool_name: Optional[str] = None,
        principal_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> list[dict]:
        """
        Returns audit log entries, optionally filtered by tool name, principal, or session.
        Enforces caller privacy boundaries.
        """
        with self._lock:
            entries = self._audit_log
            if tool_name:
                entries = [e for e in entries if e["tool_name"] == tool_name]
            if principal_id:
                entries = [e for e in entries if e.get("principal_id") in ("", principal_id)]
            elif session_id:
                entries = [e for e in entries if e.get("session_id") in ("", session_id)]
            return entries[-limit:]

    def clear(self) -> None:
        """Clear memory structures for testing."""
        with self._lock:
            self._actions.clear()
            self._by_operation_id.clear()
            self._by_confirmation_id.clear()
            self._audit_log.clear()


action_lifecycle = ActionLifecycleManager()

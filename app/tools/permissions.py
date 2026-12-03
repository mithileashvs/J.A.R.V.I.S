"""
JARVIS permission system.

Classifies every tool into SAFE / CONFIRM / BLOCKED and manages the
confirm-before-execute flow for anything that isn't SAFE. This is the
piece that was previously entirely missing: send_email and
open_application executed immediately with zero user confirmation.

Design:
- SAFE tools run immediately, no user interaction needed.
- CONFIRM tools go through request_confirmation() -> a pending entry is
  stored and broadcast to the UI; execution only proceeds once
  resolve_confirmation() is called with approved=True, driven by the
  user tapping Allow/Deny in the frontend.
- BLOCKED tools never execute automatically under any circumstance —
  there is deliberately no code path that runs a BLOCKED tool, not
  even with confirmation. Anything genuinely dangerous (arbitrary
  shell execution, deleting files outside the project, etc.) belongs
  here, not in CONFIRM.

This module does not know how to actually run a tool — tool_registry.py
owns that. permissions.py only decides whether a given tool is allowed
to run right now.
"""

import hashlib
import json
import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Awaitable, Callable, Optional

logger = logging.getLogger("jarvis-permissions")

BroadcastFn = Callable[[dict], Awaitable[None]]


class PermissionLevel(str, Enum):
    SAFE = "SAFE"                # runs automatically, no confirmation
    CONFIRM = "CONFIRM"          # requires explicit user Allow before running
    BLOCKED = "BLOCKED"          # never runs, ever — no confirmation unlocks this


@dataclass
class PendingConfirmation:
    id: str
    tool_name: str
    args: dict
    reason: str
    session_id: str = ""
    principal_id: str = ""
    fingerprint: str = ""
    canonical_target: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    expires_at: Optional[datetime] = None
    resolved: bool = False
    approved: Optional[bool] = None
    consumed: bool = False


class PermissionManager:
    """
    Holds in-memory pending confirmations with thread-safe atomic state transitions.
    Every confirmation is strictly bound to its requesting session, principal,
    tool name, exact arguments fingerprint, and expiration time.
    """

    def __init__(self) -> None:
        self._pending: dict[str, PendingConfirmation] = {}
        self._lock = threading.Lock()

    @staticmethod
    def compute_fingerprint(tool_name: str, args: dict) -> str:
        payload = f"{tool_name}:{json.dumps(args, sort_keys=True, default=str)}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def request_confirmation_sync(
        self,
        tool_name: str,
        args: dict,
        reason: str,
        session_id: str = "",
        principal_id: str = "",
        canonical_target: str = "",
        max_age_seconds: float = 60.0,
    ) -> PendingConfirmation:
        """
        Synchronously creates a pending confirmation record bound to an exact operation,
        principal identity, short expiration, and cryptographically secure UUID.
        Does not invoke async broadcast.
        """
        fingerprint = self.compute_fingerprint(tool_name, args)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        expires_at = now + timedelta(seconds=max_age_seconds)

        with self._lock:
            # Deduplicate strictly within the SAME session and principal
            for existing in self._pending.values():
                if not existing.resolved and existing.fingerprint == fingerprint:
                    if existing.session_id == session_id and existing.principal_id == principal_id:
                        logger.info(f"[permissions] Reusing existing pending confirmation {existing.id} for {tool_name}")
                        return existing

            confirmation = PendingConfirmation(
                id=str(uuid.uuid4()),
                tool_name=tool_name,
                args=args,
                reason=reason,
                session_id=session_id,
                principal_id=principal_id,
                canonical_target=canonical_target,
                fingerprint=fingerprint,
                created_at=now,
                expires_at=expires_at,
            )
            self._pending[confirmation.id] = confirmation

        logger.info(f"[permissions] Sync confirmation requested: {tool_name} ({confirmation.id}) for principal '{principal_id}'")
        return confirmation

    async def request_confirmation(
        self,
        tool_name: str,
        args: dict,
        reason: str,
        session_id: str = "",
        principal_id: str = "",
        canonical_target: str = "",
        broadcast: Optional[BroadcastFn] = None,
        max_age_seconds: float = 300.0,
    ) -> PendingConfirmation:
        fingerprint = self.compute_fingerprint(tool_name, args)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        expires_at = now + timedelta(seconds=max_age_seconds)

        with self._lock:
            # Deduplicate strictly within the SAME session (JAR-002: separate sessions must never share confirmations)
            for existing in self._pending.values():
                if not existing.resolved and existing.fingerprint == fingerprint:
                    if existing.session_id == session_id:
                        logger.info(f"[permissions] Reusing existing pending confirmation {existing.id} for {tool_name} in session '{session_id}'")
                        if broadcast is not None:
                            try:
                                await broadcast({
                                    "type": "confirmation_request",
                                    "id": existing.id,
                                    "tool": tool_name,
                                    "args": args,
                                    "reason": reason,
                                    "session_id": existing.session_id,
                                    "timestamp": existing.created_at.isoformat(),
                                })
                            except Exception as e:
                                logger.warning(f"[permissions] Broadcast failed: {e}")
                        return existing

            confirmation = PendingConfirmation(
                id=str(uuid.uuid4()),
                tool_name=tool_name,
                args=args,
                reason=reason,
                session_id=session_id,
                principal_id=principal_id,
                canonical_target=canonical_target,
                fingerprint=fingerprint,
                created_at=now,
                expires_at=expires_at,
            )
            self._pending[confirmation.id] = confirmation

        logger.info(f"[permissions] Confirmation requested: {tool_name} ({confirmation.id}) for session '{session_id}'")

        if broadcast is not None:
            try:
                await broadcast({
                    "type": "confirmation_request",
                    "id": confirmation.id,
                    "tool": tool_name,
                    "args": args,
                    "reason": reason,
                    "session_id": session_id,
                    "timestamp": confirmation.created_at.isoformat(),
                })
            except Exception as e:
                logger.warning(f"[permissions] Broadcast failed: {e}")

        return confirmation

    def resolve_confirmation(
        self,
        confirmation_id: str,
        approved: bool,
        expected_tool: Optional[str] = None,
        expected_args: Optional[dict] = None,
        session_id: Optional[str] = None,
        principal_id: Optional[str] = None,
        max_age_seconds: float = 300.0,
    ) -> Optional[PendingConfirmation]:
        with self._lock:
            confirmation = self._pending.get(confirmation_id)
            if confirmation is None:
                logger.warning(f"[permissions] Unknown confirmation id: {confirmation_id}")
                return None
            if confirmation.resolved:
                logger.warning(
                    f"[permissions] Confirmation {confirmation_id} was already resolved "
                    f"({'approved' if confirmation.approved else 'denied'}); rejecting replay/duplicate."
                )
                return None

            # Check expiry (default 5 minutes = 300 seconds)
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            age_seconds = (now - confirmation.created_at).total_seconds()
            if age_seconds > max_age_seconds or (confirmation.expires_at and now > confirmation.expires_at):
                logger.warning(
                    f"[permissions] Confirmation {confirmation_id} expired ({age_seconds:.1f}s > {max_age_seconds}s); rejecting."
                )
                confirmation.resolved = True
                confirmation.approved = False
                return None

            # Verify identity and ownership binding (fail-closed)
            from app.core import device_trust

            dev_id = device_trust.extract_device_id_from_principal(principal_id)
            if dev_id and device_trust.is_device_revoked(dev_id):
                logger.warning(f"[permissions] Rejected confirmation {confirmation_id} from revoked device '{dev_id}'.")
                confirmation.resolved = True
                confirmation.approved = False
                return None

            principal_matches = bool(
                principal_id and confirmation.principal_id and principal_id == confirmation.principal_id
            )
            companion_authorized = False
            if (
                confirmation.principal_id in ("desktop:loopback", "")
                and principal_id
                and principal_id.startswith("device:companion")
            ):
                companion_authorized, _ = device_trust.check_principal_device_policy(
                    principal_id,
                    target_owner=confirmation.principal_id or "desktop:loopback",
                    session_id=confirmation.session_id,
                    required_scope="tools:confirm",
                )
            elif (
                principal_id == "desktop:loopback"
                and confirmation.principal_id
                and confirmation.principal_id.startswith("device:companion")
            ):
                companion_authorized = True
            session_matches = bool(
                confirmation.session_id and session_id and confirmation.session_id == session_id
            )

            if confirmation.principal_id:
                # If confirmation is bound to an explicit principal, caller principal must match (or be authorized companion)
                if not (principal_matches or companion_authorized):
                    logger.warning(
                        f"[permissions] Confirmation principal mismatch for {confirmation_id}: "
                        f"expected '{confirmation.principal_id}', caller is '{principal_id}'. Invalidation enforced."
                    )
                    confirmation.resolved = True
                    confirmation.approved = False
                    return None
            elif confirmation.session_id:
                # Otherwise, session_id must match
                if not session_matches:
                    logger.warning(
                        f"[permissions] Confirmation session mismatch for {confirmation_id}: "
                        f"expected '{confirmation.session_id}', caller is '{session_id}'. Invalidation enforced."
                    )
                    confirmation.resolved = True
                    confirmation.approved = False
                    return None
            else:
                # Unowned confirmation: requires at least one authorized identifier
                if not (principal_id or session_id):
                    confirmation.resolved = True
                    confirmation.approved = False
                    return None

            # Tool mismatch check
            if expected_tool is not None and confirmation.tool_name != expected_tool:
                logger.warning(
                    f"[permissions] Confirmation tool mismatch for {confirmation_id}: "
                    f"expected '{expected_tool}', found '{confirmation.tool_name}'. Invalidation enforced."
                )
                confirmation.resolved = True
                confirmation.approved = False
                return None

            # Arguments modification check
            if expected_args is not None:
                exp_fp = self.compute_fingerprint(confirmation.tool_name, expected_args)
                if confirmation.fingerprint and confirmation.fingerprint != exp_fp:
                    logger.warning(
                        f"[permissions] Confirmation arguments fingerprint mismatch for {confirmation_id}. Invalidation enforced."
                    )
                    confirmation.resolved = True
                    confirmation.approved = False
                    return None

            # Atomic single-use state change
            confirmation.resolved = True
            confirmation.approved = approved
            logger.info(
                f"[permissions] Confirmation {confirmation_id} resolved: "
                f"{'APPROVED' if approved else 'DENIED'}"
            )
            return confirmation

    def consume_approved_confirmation(
        self,
        confirmation_id: str,
        expected_tool: Optional[str] = None,
        expected_args: Optional[dict] = None,
        principal_id: Optional[str] = None,
    ) -> PendingConfirmation:
        """
        Consumes an explicitly approved confirmation for execution (JAR-046).
        Guarantees single-use execution, rejection of unapproved or denied tokens,
        expiration enforcement, and strict principal/tool/args binding.
        """
        with self._lock:
            confirmation = self._pending.get(confirmation_id)
            if confirmation is None:
                raise PermissionError(f"Confirmation '{confirmation_id}' not found.")

            # Check if token was ever approved
            if not confirmation.resolved:
                raise PermissionError(f"Confirmation '{confirmation_id}' is pending user approval and has not been approved.")

            if not confirmation.approved:
                raise PermissionError(f"Confirmation '{confirmation_id}' was denied or rejected.")

            # Check if already consumed (single-use / replay prevention)
            if confirmation.consumed:
                raise PermissionError(f"Confirmation '{confirmation_id}' has already been consumed (replay rejected).")

            # Check expiration
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            if confirmation.expires_at and now > confirmation.expires_at:
                raise PermissionError(f"Confirmation '{confirmation_id}' has expired.")

            # Check principal binding and revocation status
            from app.core import device_trust

            for cand_p in (principal_id, confirmation.principal_id):
                dev_id = device_trust.extract_device_id_from_principal(cand_p)
                if dev_id and device_trust.is_device_revoked(dev_id):
                    raise PermissionError(f"Device '{dev_id}' credential has been revoked.")

            if confirmation.principal_id:
                if not principal_id or confirmation.principal_id != principal_id:
                    raise PermissionError(
                        f"Confirmation principal mismatch: token bound to '{confirmation.principal_id}', "
                        f"caller is '{principal_id}'."
                    )

            # Check tool binding
            if expected_tool is not None and confirmation.tool_name != expected_tool:
                raise PermissionError(
                    f"Confirmation tool mismatch: expected '{expected_tool}', "
                    f"found '{confirmation.tool_name}'."
                )

            # Check argument binding
            if expected_args is not None:
                exp_fp = self.compute_fingerprint(confirmation.tool_name, expected_args)
                if confirmation.fingerprint and confirmation.fingerprint != exp_fp:
                    raise PermissionError("Confirmation arguments fingerprint mismatch.")

            # Mark atomically consumed
            confirmation.consumed = True
            logger.info(f"[permissions] Confirmation {confirmation_id} consumed for execution of {confirmation.tool_name}")
            return confirmation

    def get_pending(self, confirmation_id: str) -> Optional[PendingConfirmation]:
        with self._lock:
            return self._pending.get(confirmation_id)

    def list_pending(
        self,
        session_id: Optional[str] = None,
        principal_id: Optional[str] = None,
    ) -> list[PendingConfirmation]:
        with self._lock:
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            items = []
            for c in self._pending.values():
                if c.resolved:
                    continue
                if c.expires_at and now > c.expires_at:
                    continue
                if principal_id:
                    from app.core import device_trust

                    dev_id = device_trust.extract_device_id_from_principal(principal_id)
                    if dev_id and device_trust.is_device_revoked(dev_id):
                        return []
                    is_owner = bool(c.principal_id and c.principal_id == principal_id)
                    is_companion = False
                    if (
                        c.principal_id in ("desktop:loopback", "")
                        and principal_id.startswith("device:companion")
                    ):
                        is_companion, _ = device_trust.check_principal_device_policy(
                            principal_id,
                            target_owner=c.principal_id or "desktop:loopback",
                            session_id=c.session_id,
                            required_scope="tools:confirm",
                        )
                    elif (
                        principal_id == "desktop:loopback"
                        and c.principal_id
                        and c.principal_id.startswith("device:companion")
                    ):
                        is_companion = True
                    is_session_unowned = bool(
                        not c.principal_id and session_id and c.session_id and c.session_id == session_id
                    )
                    if not (is_owner or is_companion or is_session_unowned):
                        continue
                    if session_id and c.session_id and c.session_id != session_id:
                        continue
                elif session_id and c.session_id and c.session_id != session_id:
                    continue
                items.append(c)
            return items

    def clear_all_pending(self) -> int:
        """Emergency stop / cancellation: reject and clear all unresolved pending confirmations."""
        with self._lock:
            count = 0
            for c in self._pending.values():
                if not c.resolved:
                    c.resolved = True
                    c.approved = False
                    count += 1
            logger.info(f"[permissions] Emergency stop cleared {count} pending confirmation(s)")
            return count

    def revoke_pending_for_principal(self, principal_id: str) -> int:
        """Immediately invalidate all pending confirmations belonging to a revoked principal."""
        if not principal_id:
            return 0
        with self._lock:
            count = 0
            for c in self._pending.values():
                if not c.resolved and c.principal_id == principal_id:
                    c.resolved = True
                    c.approved = False
                    count += 1
            if count:
                logger.info(f"[permissions] Revoked {count} pending confirmation(s) for '{principal_id}'")
            return count

    def clear_resolved(self, older_than_seconds: int = 300) -> None:
        """Housekeeping — drop resolved/stale entries so this dict doesn't grow forever."""
        with self._lock:
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            stale_ids = [
                cid for cid, c in self._pending.items()
                if c.resolved or (now - c.created_at).total_seconds() > older_than_seconds
            ]
            for cid in stale_ids:
                del self._pending[cid]


# Single shared instance, mirroring state_manager's pattern in state.py.
permission_manager = PermissionManager()

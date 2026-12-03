"""
app/ws/manager.py - WebSocket Connection Manager for session-aware routing and broadcasts.
"""

from typing import Optional, Set, Dict, List
import asyncio
import logging
from fastapi import WebSocket

logger = logging.getLogger(__name__)


PRIVATE_EVENT_TYPES = {
    "token",
    "chat_token",
    "chat_stream_start",
    "chat_stream_end",
    "chat_stream_cancelled",
    "chat_error",
    "message",
    "confirmation_request",
    "confirmation_resolved",
    "confirmation_expired",
    "voice_transcript",
    "voice_audio_chunk",
    "voice_error",
    "tool_result",
    "tool_call",
    "tool_executing",
}


class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []
        self._connection_sessions: dict[WebSocket, set[str]] = {}
        self._session_connections: dict[str, set[WebSocket]] = {}
        self._connection_principals: dict[WebSocket, str] = {}
        self._session_owners: dict[str, str] = {}
        self._session_authorized_principals: dict[str, set[str]] = {}
        self._connection_locks: dict[WebSocket, asyncio.Lock] = {}

    def register_principal(self, ws: WebSocket, principal_id: str):
        """Bind an authenticated identity (e.g. desktop:loopback or device:companion) to a connection."""
        self._connection_principals[ws] = principal_id

    def get_principal(self, ws: WebSocket) -> str:
        return self._connection_principals.get(ws, "")

    def is_session_authorized(self, session_id: str, principal_id: str) -> bool:
        """
        Verify whether an authenticated principal is authorized to access a session.
        A client-supplied session ID is not proof of ownership.
        """
        if not session_id or not principal_id:
            return False

        from app.core import device_trust

        # Revoked companion devices fail closed unconditionally
        dev_id = device_trust.extract_device_id_from_principal(principal_id)
        if dev_id and device_trust.is_device_revoked(dev_id):
            return False

        # Explicit per-session grant (in-memory or SQLite)
        authorized = self._session_authorized_principals.get(session_id, set())
        if principal_id in authorized or device_trust.has_explicit_session_grant(session_id, principal_id):
            return True

        # Determine session owner (in-memory first, then SQLite registry)
        owner = self._session_owners.get(session_id)
        target_isolated = False
        if not owner:
            db_owner = device_trust.get_session_owner(session_id)
            if db_owner:
                owner, target_isolated = db_owner

        # First claim on an unowned session
        if not owner:
            ok, _ = device_trust.check_principal_device_policy(principal_id)
            return ok

        ok, _ = device_trust.check_principal_device_policy(
            principal_id,
            target_owner=owner,
            session_id=session_id,
            target_isolated=target_isolated,
        )
        return ok

    def authorize_companion(self, session_id: str, companion_principal: str):
        """Explicitly authorize a paired companion device to access a session."""
        self._session_authorized_principals.setdefault(session_id, set()).add(companion_principal)

    async def disconnect_principal(self, principal_id: str, reason: str = "Device access revoked") -> int:
        """Immediately close all active WebSockets bound to the given principal."""
        targets = [
            ws for ws in list(self.active)
            if self._connection_principals.get(ws) == principal_id
        ]
        closed = 0
        for ws in targets:
            try:
                await ws.close(code=4403, reason=reason)
            except Exception:
                pass
            self.disconnect(ws)
            closed += 1
        return closed

    async def connect(self, ws: WebSocket, session_id: Optional[str] = None, principal_id: Optional[str] = None):
        try:
            await ws.accept()
        except RuntimeError:
            pass  # Already accepted during authentication handshake
        if ws not in self.active:
            self.active.append(ws)
        if principal_id:
            self.register_principal(ws, principal_id)
        if session_id:
            self.bind_session(ws, session_id, principal_id=principal_id)

    def bind_session(self, ws: WebSocket, session_id: str, principal_id: Optional[str] = None) -> bool:
        """
        Bind a WebSocket to a session ID if the principal is authorized.
        Returns True if bound successfully, False if unauthorized.
        """
        if not session_id or not isinstance(session_id, str):
            return False

        eff_principal = principal_id or self.get_principal(ws) or "desktop:loopback"

        if not self.is_session_authorized(session_id, eff_principal):
            return False

        # Register ownership if claiming new session
        if session_id not in self._session_owners:
            self._session_owners[session_id] = eff_principal
            self._session_authorized_principals.setdefault(session_id, set()).add(eff_principal)

        if ws not in self._connection_sessions:
            self._connection_sessions[ws] = set()
        self._connection_sessions[ws].add(session_id)

        if session_id not in self._session_connections:
            self._session_connections[session_id] = set()
        self._session_connections[session_id].add(ws)
        return True

    def unbind_session(self, ws: WebSocket, session_id: str):
        if ws in self._connection_sessions:
            self._connection_sessions[ws].discard(session_id)
            if not self._connection_sessions[ws]:
                del self._connection_sessions[ws]
        if session_id in self._session_connections:
            self._session_connections[session_id].discard(ws)
            if not self._session_connections[session_id]:
                del self._session_connections[session_id]

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)
        self._connection_principals.pop(ws, None)
        self._connection_locks.pop(ws, None)
        if ws in self._connection_sessions:
            bound_sessions = list(self._connection_sessions[ws])
            for sess in bound_sessions:
                if sess in self._session_connections:
                    self._session_connections[sess].discard(ws)
                    if not self._session_connections[sess]:
                        del self._session_connections[sess]
            del self._connection_sessions[ws]

    def get_sessions_for_connection(self, ws: WebSocket) -> set[str]:
        return set(self._connection_sessions.get(ws, set()))

    def get_connections_for_session(self, session_id: str) -> set[WebSocket]:
        return set(self._session_connections.get(session_id, set()))

    @property
    def has_active_clients(self) -> bool:
        return len(self.active) > 0

    async def broadcast(self, data: dict, session_id: Optional[str] = None) -> int:
        """
        Broadcasts message data.
        Private events route strictly and only to connections authorized and bound to target_session.
        Private events without an authorized target fail closed under all circumstances.
        Global events (state, metrics) broadcast to all active connections.
        Employs concurrent delivery with per-connection lock and timeout isolation (JAR-009).
        """
        target_session = session_id or data.get("session_id")
        event_type = data.get("type", "")

        targets: list[WebSocket] = []
        if target_session:
            bound_ws = self._session_connections.get(target_session, set())
            targets = [ws for ws in self.active if ws in bound_ws]
        elif event_type in PRIVATE_EVENT_TYPES:
            # Private events without an authorized target fail closed (never broadcast)
            targets = []
        else:
            # Genuinely global events (e.g. state, metrics, system notifications)
            targets = list(self.active)

        if not targets:
            return 0

        async def _deliver(ws: WebSocket) -> bool:
            lock = self._connection_locks.setdefault(ws, asyncio.Lock())
            try:
                # JAR-038: Bound lock acquisition wait (1.5s max) so slow connection lock holding doesn't block forever
                await asyncio.wait_for(lock.acquire(), timeout=1.5)
                try:
                    await asyncio.wait_for(ws.send_json(data), timeout=2.0)
                finally:
                    lock.release()
                return True
            except Exception as e:
                if event_type in ("confirmation_request", "tool_result", "confirmation_resolved"):
                    logger.warning(f"[ws.manager] Critical event '{event_type}' delivery failed for client: {e}")
                else:
                    logger.debug(f"[ws.manager] Delivery failed for client: {e}")
                return False

        # Deliver concurrently to avoid slow-client starvation
        results = await asyncio.gather(*[_deliver(ws) for ws in targets], return_exceptions=True)

        dead = []
        sent_count = 0
        for ws, res in zip(targets, results):
            if res is True:
                sent_count += 1
            else:
                dead.append(ws)

        for ws in dead:
            self.disconnect(ws)

        return sent_count

    async def send_personal(self, ws: WebSocket, data: dict, timeout: float = 2.0):
        lock = self._connection_locks.setdefault(ws, asyncio.Lock())
        try:
            # JAR-038: Bound lock acquisition wait (1.5s max)
            await asyncio.wait_for(lock.acquire(), timeout=1.5)
            try:
                await asyncio.wait_for(ws.send_json(data), timeout=timeout)
            finally:
                lock.release()
        except Exception as e:
            event_type = data.get("type", "")
            if event_type in ("confirmation_request", "tool_result", "confirmation_resolved"):
                logger.warning(f"[ws.manager] Critical event '{event_type}' personal delivery failed: {e}")
            self.disconnect(ws)


manager = ConnectionManager()

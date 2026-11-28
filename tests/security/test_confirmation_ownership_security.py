"""
tests/security/test_confirmation_ownership_security.py

Regression tests for Security Task C — Confirmation Ownership & Approval Security (JAR-002, JAR-012):
1. Normal confirmation request and resolution.
2. Separate sessions do not share confirmation IDs (deduplication session scoping).
3. Cross-session approval attempt is rejected.
4. Single-use confirmation enforcement (replay rejection).
5. Concurrent approvals resolve atomically (no double execution).
6. Expired confirmations are rejected.
7. Argument modification invalidates approval.
8. Re-checking blocked tools prevents execution even if approved.
"""

import time
import pytest
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient

from app.main import app
from app.tools.permissions import permission_manager, PermissionManager, PermissionLevel
from app.tools.tool_registry import tool_registry


@pytest.fixture(autouse=True)
def clean_confirmations():
    permission_manager.clear_all_pending()
    permission_manager._pending.clear()
    yield
    permission_manager.clear_all_pending()
    permission_manager._pending.clear()


@pytest.mark.asyncio
async def test_session_scoped_deduplication():
    """Identical actions in different sessions must generate distinct confirmation IDs (JAR-002)."""
    c1 = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-1"
    )
    c2 = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-2"
    )
    assert c1.id != c2.id, "Separate sessions must NEVER share confirmation IDs"

    # Within the same session, deduplication is preserved
    c1_dup = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-1"
    )
    assert c1_dup.id == c1.id, "Same session must reuse existing active confirmation"


@pytest.mark.asyncio
async def test_cross_session_approval_rejected():
    """An approval request from session-B must not approve session-A's confirmation (JAR-012)."""
    c = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-A"
    )
    # Attempt to resolve from session-B
    resolved = permission_manager.resolve_confirmation(
        c.id, approved=True, session_id="session-B"
    )
    assert resolved is None, "Cross-session approval must be rejected"

    # Now verify it can be resolved by session-A if not expired/resolved
    # Since cross-session attempt invalidated it, check status:
    assert c.resolved is True
    assert c.approved is False


@pytest.mark.asyncio
async def test_single_use_and_replay_rejected():
    """A confirmation can only be resolved once; duplicate calls must be rejected."""
    c = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-1"
    )
    res1 = permission_manager.resolve_confirmation(c.id, approved=True, session_id="session-1")
    assert res1 is not None
    assert res1.approved is True

    # Second call (replay) must return None
    res2 = permission_manager.resolve_confirmation(c.id, approved=True, session_id="session-1")
    assert res2 is None


@pytest.mark.asyncio
async def test_expired_confirmation_rejected():
    """Confirmations older than max_age_seconds must be rejected."""
    c = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-1"
    )
    # Simulate past creation time
    c.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=350)
    c.expires_at = c.created_at + timedelta(seconds=300)

    res = permission_manager.resolve_confirmation(c.id, approved=True, session_id="session-1")
    assert res is None, "Expired confirmation must be rejected"


@pytest.mark.asyncio
async def test_argument_modification_invalidates_approval():
    """If arguments are modified after confirmation request, approval must be rejected."""
    c = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-1"
    )
    modified_args = {"app_name": "powershell"}
    res = permission_manager.resolve_confirmation(
        c.id, approved=True, expected_args=modified_args, session_id="session-1"
    )
    assert res is None, "Modified arguments must invalidate approval"


def test_concurrent_approval_atomic():
    """Concurrent approval attempts must resolve atomically with exactly one winner."""
    pm = PermissionManager()
    import asyncio
    loop = asyncio.new_event_loop()
    c = loop.run_until_complete(
        pm.request_confirmation("open_application", {"app_name": "calculator"}, "Launch app", session_id="s1")
    )
    loop.close()

    results = []

    def attempt_resolve(i):
        return pm.resolve_confirmation(c.id, approved=True, session_id="s1")

    with ThreadPoolExecutor(max_workers=5) as ex:
        futures = [ex.submit(attempt_resolve, i) for i in range(5)]
        for f in futures:
            results.append(f.result())

    successful = [r for r in results if r is not None]
    assert len(successful) == 1, f"Expected exactly 1 resolution, got {len(successful)}"


def test_api_endpoint_cross_session_rejected():
    """Via HTTP API: POST /confirmations/{id} rejects cross-session approval."""
    import asyncio
    loop = asyncio.new_event_loop()
    c = loop.run_until_complete(
        permission_manager.request_confirmation(
            "open_application", {"app_name": "calculator"}, "Launch app", session_id="session-1"
        )
    )
    loop.close()

    client = TestClient(app)
    # Session-2 tries to approve session-1 confirmation
    resp = client.post(
        f"/confirmations/{c.id}",
        json={"approved": True, "session_id": "session-2"}
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_cross_principal_approval_rejected():
    """Approval attempt by a different principal must fail closed."""
    c = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app",
        session_id="s1", principal_id="user_alice"
    )
    # user_bob attempts to approve
    res = permission_manager.resolve_confirmation(
        c.id, approved=True, session_id="s1", principal_id="user_bob"
    )
    assert res is None, "Cross-principal approval must be rejected"


@pytest.mark.asyncio
async def test_omitted_session_id_cannot_bypass_ownership():
    """An attacker omitting session_id must not bypass confirmation ownership."""
    c = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app",
        session_id="s_private", principal_id="desktop:loopback"
    )
    # Attacker calls without session_id and without authorized principal
    res = permission_manager.resolve_confirmation(
        c.id, approved=True, session_id=None, principal_id="device:untrusted"
    )
    assert res is None, "Omission of session_id must fail closed"


@pytest.mark.asyncio
async def test_authorized_companion_device_approval():
    """A paired mobile companion device is authorized to approve desktop loopback confirmations."""
    c = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calculator"}, "Launch app",
        session_id="desktop_session", principal_id="desktop:loopback"
    )
    # Authorized companion approves
    res = permission_manager.resolve_confirmation(
        c.id, approved=True, principal_id="device:companion:phone_1"
    )
    assert res is not None
    assert res.approved is True


@pytest.mark.asyncio
async def test_unauthorized_pending_confirmation_listing():
    """List pending confirmations must filter out confirmations belonging to other principals/sessions."""
    c1 = await permission_manager.request_confirmation(
        "open_application", {"app_name": "calc"}, "Launch app",
        session_id="s_alice", principal_id="user_alice"
    )
    c2 = await permission_manager.request_confirmation(
        "open_application", {"app_name": "notepad"}, "Launch app",
        session_id="s_bob", principal_id="user_bob"
    )

    # Alice lists pending
    alice_pending = permission_manager.list_pending(session_id="s_alice", principal_id="user_alice")
    alice_ids = {p.id for p in alice_pending}
    assert c1.id in alice_ids
    assert c2.id not in alice_ids


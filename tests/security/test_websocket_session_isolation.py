import pytest
from unittest.mock import AsyncMock
from app.ws.manager import ConnectionManager


@pytest.mark.asyncio
async def test_session_binding_and_cleanup():
    manager = ConnectionManager()
    ws1 = AsyncMock()
    ws2 = AsyncMock()

    await manager.connect(ws1, session_id="session-1")
    await manager.connect(ws2, session_id="session-2")

    assert manager.get_sessions_for_connection(ws1) == {"session-1"}
    assert manager.get_sessions_for_connection(ws2) == {"session-2"}
    assert manager.get_connections_for_session("session-1") == {ws1}
    assert manager.get_connections_for_session("session-2") == {ws2}

    # Bind another session to ws1
    manager.bind_session(ws1, "session-shared")
    assert manager.get_sessions_for_connection(ws1) == {"session-1", "session-shared"}

    # Disconnect ws1
    manager.disconnect(ws1)
    assert ws1 not in manager.active
    assert manager.get_sessions_for_connection(ws1) == set()
    assert manager.get_connections_for_session("session-1") == set()
    assert manager.get_connections_for_session("session-shared") == set()
    assert manager.get_connections_for_session("session-2") == {ws2}


@pytest.mark.asyncio
async def test_private_event_session_isolation():
    manager = ConnectionManager()
    ws_alice = AsyncMock()
    ws_bob = AsyncMock()

    await manager.connect(ws_alice, session_id="alice-session")
    await manager.connect(ws_bob, session_id="bob-session")

    # Send a private chat message to alice-session
    alice_msg = {
        "type": "message",
        "role": "assistant",
        "content": "Secret note for Alice",
        "session_id": "alice-session",
    }
    sent = await manager.broadcast(alice_msg)
    assert sent == 1
    ws_alice.send_json.assert_called_once_with(alice_msg)
    ws_bob.send_json.assert_not_called()

    # Send a confirmation request to bob-session
    bob_confirm = {
        "type": "confirmation_request",
        "confirmation_id": "conf-999",
        "tool": "delete_file",
        "session_id": "bob-session",
    }
    sent = await manager.broadcast(bob_confirm)
    assert sent == 1
    ws_bob.send_json.assert_called_once_with(bob_confirm)
    # Alice should still only have been called once
    assert ws_alice.send_json.call_count == 1


@pytest.mark.asyncio
async def test_private_event_without_session_fails_closed_when_multiple_clients():
    manager = ConnectionManager()
    ws_alice = AsyncMock()
    ws_bob = AsyncMock()

    await manager.connect(ws_alice, session_id="alice-session")
    await manager.connect(ws_bob, session_id="bob-session")

    # Private token event without any session specified
    private_token = {
        "type": "chat_token",
        "token": "leaked_word",
    }
    sent = await manager.broadcast(private_token)
    assert sent == 0
    ws_alice.send_json.assert_not_called()
    ws_bob.send_json.assert_not_called()


@pytest.mark.asyncio
async def test_global_events_broadcast_to_all_clients():
    manager = ConnectionManager()
    ws_alice = AsyncMock()
    ws_bob = AsyncMock()

    await manager.connect(ws_alice, session_id="alice-session")
    await manager.connect(ws_bob, session_id="bob-session")

    global_metric = {
        "type": "metrics",
        "cpu_percent": 12.5,
    }
    sent = await manager.broadcast(global_metric)
    assert sent == 2
    ws_alice.send_json.assert_called_once_with(global_metric)
    ws_bob.send_json.assert_called_once_with(global_metric)


@pytest.mark.asyncio
async def test_single_unauthorized_client_fails_closed_for_private_events():
    manager = ConnectionManager()
    ws_unauth = AsyncMock()

    # Single client connects without an authorized session
    await manager.connect(ws_unauth, principal_id="anonymous")

    # Private token event targeted to session-xyz
    private_token = {
        "type": "chat_token",
        "token": "sensitive_data",
        "session_id": "session-xyz",
    }
    sent = await manager.broadcast(private_token)
    assert sent == 0
    ws_unauth.send_json.assert_not_called()

    # Private token event without any session specified must also fail closed
    private_unscoped = {
        "type": "chat_token",
        "token": "sensitive_unscoped",
    }
    sent = await manager.broadcast(private_unscoped)
    assert sent == 0
    ws_unauth.send_json.assert_not_called()


@pytest.mark.asyncio
async def test_unauthorized_session_binding_and_switching_rejected():
    manager = ConnectionManager()
    ws_desktop = AsyncMock()
    ws_attacker = AsyncMock()

    # Desktop user creates session-secure
    await manager.connect(ws_desktop, session_id="session-secure", principal_id="desktop:loopback")
    assert manager.get_sessions_for_connection(ws_desktop) == {"session-secure"}

    # Attacker tries to connect and hijack session-secure
    await manager.connect(ws_attacker, principal_id="device:untrusted_hacker")
    bound = manager.bind_session(ws_attacker, "session-secure")
    assert bound is False
    assert "session-secure" not in manager.get_sessions_for_connection(ws_attacker)
    assert ws_attacker not in manager.get_connections_for_session("session-secure")


@pytest.mark.asyncio
async def test_authorized_companion_synchronization():
    manager = ConnectionManager()
    ws_desktop = AsyncMock()
    ws_companion = AsyncMock()

    # Desktop initializes session-sync
    await manager.connect(ws_desktop, session_id="session-sync", principal_id="desktop:loopback")

    # Authenticated companion connects and binds to session-sync
    await manager.connect(ws_companion, principal_id="device:companion:phone_1")
    bound = manager.bind_session(ws_companion, "session-sync")
    assert bound is True

    # Private broadcast to session-sync must reach both synchronized endpoints
    sync_msg = {
        "type": "message",
        "role": "assistant",
        "content": "Synchronized message",
        "session_id": "session-sync",
    }
    sent = await manager.broadcast(sync_msg)
    assert sent == 2
    ws_desktop.send_json.assert_called_once_with(sync_msg)
    ws_companion.send_json.assert_called_once_with(sync_msg)


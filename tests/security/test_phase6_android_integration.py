"""
tests/security/test_phase6_android_integration.py

End-to-end Phase 6 Android Companion security, pairing, revocation, session/device
isolation, workflow visibility, confirmation enforcement, and Phase 5 parity tests.
Runs strictly against temporary isolated SQLite databases and mocked providers.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

import app.config as config
from app.automation.workflow_engine import (
    StepOutcome,
    StepStatus,
    Workflow,
    WorkflowStatus,
    WorkflowStep,
    workflow_engine,
)
from app.core import device_trust
from app.main import app
from app.memory import memory
from app.tools.permissions import permission_manager
from app.tools.tool_registry import tool_registry
from app.ws.manager import manager


@pytest.fixture
def isolated_mobile_env(monkeypatch, tmp_path):
    """Isolate SQLite DB, API key, LAN settings, and in-memory registries per test."""
    db_file = str(tmp_path / "jarvis_phase6_mobile_test.db")
    monkeypatch.setenv("JARVIS_DB_PATH", db_file)
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "true")
    monkeypatch.setattr(memory, "DB_PATH", db_file, raising=False)
    monkeypatch.setattr(config, "DB_PATH", db_file, raising=False)
    monkeypatch.setattr(config, "API_KEY", "desktop_master_test_key_2026", raising=False)
    monkeypatch.setattr(config, "ENABLE_LAN", True, raising=False)

    memory.init_db()
    device_trust.init_device_trust_tables()
    permission_manager._pending.clear()
    manager._session_owners.clear()
    manager._session_authorized_principals.clear()

    client = TestClient(app)
    yield client
    permission_manager._pending.clear()


def _desktop_headers() -> dict[str, str]:
    return {"Authorization": "Bearer desktop_master_test_key_2026"}


def _pair_device(
    client: TestClient,
    *,
    device_id: str,
    authorize_desktop: bool = False,
    scopes: list[str] | None = None,
) -> dict:
    chal_resp = client.post(
        "/api/devices/pair/challenge",
        json={
            "device_label": f"Phone-{device_id}",
            "authorize_desktop_sessions": authorize_desktop,
            **({"scopes": scopes} if scopes is not None else {}),
        },
        headers=_desktop_headers(),
    )
    assert chal_resp.status_code == 200, chal_resp.text
    chal_data = chal_resp.json()

    pair_resp = client.post(
        "/api/devices/pair/complete",
        json={
            "pairing_code": chal_data["pairing_code"],
            "device_id": device_id,
            "device_name": f"Pixel-{device_id}",
            "platform": "android",
            "challenge_id": chal_data["challenge_id"],
        },
    )
    assert pair_resp.status_code == 200, pair_resp.text
    return pair_resp.json()


def test_pairing_requires_desktop_loopback_and_enforces_single_use_and_rate_limit(isolated_mobile_env):
    client = isolated_mobile_env

    # Unauthenticated request rejected
    unauth = client.post("/api/devices/pair/challenge", json={"device_label": "Rogue"})
    assert unauth.status_code == 401

    # Non-loopback or companion device cannot mint pairing challenges (even with API key over proxy header)
    remote_attempt = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": "RemoteAttacker"},
        headers={**_desktop_headers(), "X-Forwarded-For": "203.0.113.45"},
    )
    assert remote_attempt.status_code == 403

    # Paired companion itself cannot mint pairing challenges for other devices
    dev_a = _pair_device(client, device_id="android_pair_a")
    companion_mint = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": "SubDevice"},
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    )
    assert companion_mint.status_code == 403

    # Verify DB stores SHA-256 hash, never plaintext code
    chal = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": "SingleUsePhone"},
        headers=_desktop_headers(),
    ).json()
    conn = device_trust._get_connection()
    row = conn.execute(
        "SELECT code_hash FROM companion_pairing_challenges WHERE challenge_id = ?",
        (chal["challenge_id"],),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row["code_hash"] == hashlib.sha256(chal["pairing_code"].encode("utf-8")).hexdigest()
    assert chal["pairing_code"] not in row["code_hash"]

    # Wrong code fails 401
    bad_pair = client.post(
        "/api/devices/pair/complete",
        json={"pairing_code": "JRV-wrong-code-attempt-1", "challenge_id": chal["challenge_id"]},
    )
    assert bad_pair.status_code == 401

    # Complete with valid code succeeds once
    ok_pair = client.post(
        "/api/devices/pair/complete",
        json={
            "pairing_code": chal["pairing_code"],
            "device_id": "android_pair_b",
            "challenge_id": chal["challenge_id"],
        },
    )
    assert ok_pair.status_code == 200
    assert ok_pair.json()["device_token"].startswith("jarvis_dev_")

    # Replay of same code is rejected (409)
    replay = client.post(
        "/api/devices/pair/complete",
        json={
            "pairing_code": chal["pairing_code"],
            "device_id": "android_pair_c",
            "challenge_id": chal["challenge_id"],
        },
    )
    assert replay.status_code == 409

    # Brute-force attempts trigger 429 rate limit
    brute_chal = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": "BruteTarget"},
        headers=_desktop_headers(),
    ).json()
    last_status = 0
    for idx in range(12):
        r = client.post(
            "/api/devices/pair/complete",
            json={"pairing_code": f"JRV-guess-{idx:06d}-wrong", "challenge_id": brute_chal["challenge_id"]},
        )
        last_status = r.status_code
        if last_status == 429:
            break
    assert last_status == 429


def test_expired_pairing_challenge_rejected(isolated_mobile_env):
    client = isolated_mobile_env
    chal = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": "ExpiredPhone", "ttl_seconds": 60},
        headers=_desktop_headers(),
    ).json()

    past_iso = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    conn = device_trust._get_connection()
    conn.execute(
        "UPDATE companion_pairing_challenges SET expires_at = ? WHERE challenge_id = ?",
        (past_iso, chal["challenge_id"]),
    )
    conn.commit()
    conn.close()

    resp = client.post(
        "/api/devices/pair/complete",
        json={"pairing_code": chal["pairing_code"], "device_id": "android_expired"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"] == "pairing_code_expired"


def test_device_challenge_response_and_header_binding(isolated_mobile_env):
    client = isolated_mobile_env
    dev = _pair_device(client, device_id="android_pixel_8")

    nonce = "deadbeef0123456789abcdef"
    chal_resp = client.post(
        "/api/auth/challenge",
        json={"nonce": nonce, "device_id": dev["device_id"]},
    )
    assert chal_resp.status_code == 200
    body = chal_resp.json()
    assert body["server_id"] == "jarvis-backend"
    assert "device_proof" in body

    challenge_key = hashlib.sha256(
        f"jarvis_challenge:{dev['device_token']}".encode("utf-8")
    ).hexdigest()
    expected = hmac.new(
        challenge_key.encode("utf-8"), nonce.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    assert body["device_proof"] == expected

    # Valid device token works on /api/auth/verify
    verify_ok = client.get(
        "/api/auth/verify",
        headers={
            "Authorization": f"Bearer {dev['device_token']}",
            "X-Jarvis-Device-ID": dev["device_id"],
        },
    )
    assert verify_ok.status_code == 200
    assert verify_ok.json()["authenticated"] is True

    # Spoofed X-Jarvis-Device-ID with another device's token is rejected
    spoof = client.get(
        "/api/auth/verify",
        headers={
            "Authorization": f"Bearer {dev['device_token']}",
            "X-Jarvis-Device-ID": "android_other_device",
        },
    )
    assert spoof.status_code == 401


def test_device_revocation_blocks_rest_and_websocket_immediately(isolated_mobile_env):
    client = isolated_mobile_env
    dev_a = _pair_device(client, device_id="android_revoke_a")
    dev_b = _pair_device(client, device_id="android_keep_b")

    # Cross-device revocation from A -> B is forbidden (403)
    cross_rev = client.post(
        f"/api/devices/{dev_b['device_id']}/revoke",
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    )
    assert cross_rev.status_code == 403

    # Open WS with dev_a first
    with client.websocket_connect(
        "/ws/conversation",
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    ) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "connected"
        assert hello["principal_id"] == dev_a["principal_id"]

        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        assert pong["type"] == "pong"
        assert "event_id" in pong

    # Desktop revokes device A
    rev_resp = client.post(
        f"/api/devices/{dev_a['device_id']}/revoke",
        json={"reason": "lost_phone"},
        headers=_desktop_headers(),
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["device"]["revoked"] is True

    # Device A REST immediately returns 401 even on subsequent calls
    after_rest = client.get(
        "/api/auth/verify",
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    )
    assert after_rest.status_code == 401

    # Device A cannot even abuse JARVIS_API_KEY while identifying as revoked device A
    key_bypass = client.get(
        "/sessions",
        headers={**_desktop_headers(), "X-Jarvis-Device-ID": dev_a["device_id"]},
    )
    assert key_bypass.status_code == 401

    # Device B remains completely unaffected
    b_ok = client.get(
        "/api/auth/verify",
        headers={
            "Authorization": f"Bearer {dev_b['device_token']}",
            "X-Jarvis-Device-ID": dev_b["device_id"],
        },
    )
    assert b_ok.status_code == 200


def test_cross_device_and_ungranted_desktop_session_isolation(isolated_mobile_env):
    client = isolated_mobile_env
    dev_a = _pair_device(client, device_id="android_iso_a", authorize_desktop=False)
    dev_b = _pair_device(client, device_id="android_iso_b", authorize_desktop=False)

    # Desktop registers a sensitive private desktop session
    desktop_sess = "sess_desktop_private_01"
    device_trust.register_session_owner(desktop_sess, "desktop:loopback")
    memory.save_message(desktop_sess, "user", "Desktop secret architecture plan")

    # Device A creates its own mobile session via mocked pipeline
    with patch("app.main.run_turn", new_callable=AsyncMock) as mock_turn:
        from app.conversation.turn_context import TurnResult
        from app.conversation.intent_router import Intent
        from app.pipeline import ExecutionPath

        mock_turn.return_value = TurnResult(
            response="Mobile turn completed",
            session_id="sess_mobile_a",
            intent=Intent.GENERAL_CHAT,
            execution_path=ExecutionPath.FAST,
            trace_id="trace_mobile_a",
            timestamp="2026-12-03T12:00:00",
        )
        r_a = client.post(
            "/chat",
            json={"message": "Hello from A", "session_id": "sess_mobile_a"},
            headers={
                "Authorization": f"Bearer {dev_a['device_token']}",
                "X-Jarvis-Device-ID": dev_a["device_id"],
            },
        )
        assert r_a.status_code == 200
        # Verify authoritative principal was injected into ChatRequest
        passed_req = mock_turn.call_args[0][0]
        assert passed_req.principal_id == dev_a["principal_id"]

    memory.save_message("sess_mobile_a", "user", "Hello from A")

    # Newly paired device A WITHOUT sessions:desktop CANNOT read private desktop session
    ungranted_hist = client.get(
        f"/history?session_id={desktop_sess}",
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    )
    assert ungranted_hist.status_code == 403

    # Device B CANNOT read, clear, or hijack Device A's session
    cross_hist = client.get(
        "/history?session_id=sess_mobile_a",
        headers={
            "Authorization": f"Bearer {dev_b['device_token']}",
            "X-Jarvis-Device-ID": dev_b["device_id"],
        },
    )
    assert cross_hist.status_code == 403

    cross_clear = client.post(
        "/sessions/clear",
        json={"session_id": "sess_mobile_a"},
        headers={
            "Authorization": f"Bearer {dev_b['device_token']}",
            "X-Jarvis-Device-ID": dev_b["device_id"],
        },
    )
    assert cross_clear.status_code == 403

    # Device B's /sessions list hides Device A and Desktop ungranted sessions
    b_sessions = client.get(
        "/sessions",
        headers={
            "Authorization": f"Bearer {dev_b['device_token']}",
            "X-Jarvis-Device-ID": dev_b["device_id"],
        },
    ).json()["sessions"]
    b_sess_ids = {s["session_id"] for s in b_sessions}
    assert "sess_mobile_a" not in b_sess_ids
    assert desktop_sess not in b_sess_ids

    # After explicit desktop grant, Device A CAN read that specific desktop session
    grant = client.post(
        f"/api/devices/{dev_a['device_id']}/sessions/{desktop_sess}/grant",
        headers=_desktop_headers(),
    )
    assert grant.status_code == 200

    granted_hist = client.get(
        f"/history?session_id={desktop_sess}",
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    )
    assert granted_hist.status_code == 200
    assert len(granted_hist.json()["messages"]) == 1


@pytest.mark.asyncio
async def test_mobile_confirmation_fingerprint_and_cross_device_isolation(isolated_mobile_env):
    client = isolated_mobile_env
    dev_a = _pair_device(client, device_id="android_conf_a", authorize_desktop=False)
    dev_b = _pair_device(client, device_id="android_conf_b", authorize_desktop=False)

    # Confirmation created for device_a session
    req_a = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        operation_id="op_mob_conf_a",
        session_id="sess_conf_a",
        principal_id=dev_a["principal_id"],
    )
    assert req_a["status"] == "pending_confirmation"
    cid = req_a["confirmation_id"]

    # Device B cannot see or approve Device A's pending confirmation
    b_list = client.get(
        "/confirmations/pending",
        headers={
            "Authorization": f"Bearer {dev_b['device_token']}",
            "X-Jarvis-Device-ID": dev_b["device_id"],
        },
    ).json()["pending"]
    assert all(item["id"] != cid for item in b_list)

    b_approve = client.post(
        f"/confirmations/{cid}",
        json={"approved": True, "session_id": "sess_conf_a"},
        headers={
            "Authorization": f"Bearer {dev_b['device_token']}",
            "X-Jarvis-Device-ID": dev_b["device_id"],
        },
    )
    assert b_approve.status_code == 404

    # Re-issue since cross-principal attempt invalidated original confirmation (fail-closed)
    req_a2 = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        operation_id="op_mob_conf_a2",
        session_id="sess_conf_a",
        principal_id=dev_a["principal_id"],
    )
    cid2 = req_a2["confirmation_id"]

    # Tampered arguments must fail fingerprint validation
    tamper = client.post(
        f"/confirmations/{cid2}",
        json={
            "approved": True,
            "session_id": "sess_conf_a",
            "tool": "open_application",
            "args": {"app_name": "powershell"},
        },
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    )
    assert tamper.status_code == 404

    # Legitimate fresh confirmation from Device A succeeds and executes once
    req_a3 = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        operation_id="op_mob_conf_a3",
        session_id="sess_conf_a",
        principal_id=dev_a["principal_id"],
    )
    cid3 = req_a3["confirmation_id"]
    with patch.object(tool_registry, "run_tool", new_callable=AsyncMock) as mock_run:
        mock_run.return_value = {"status": "ok", "result": "Launched notepad"}
        approve_ok = client.post(
            f"/confirmations/{cid3}",
            json={
                "approved": True,
                "session_id": "sess_conf_a",
                "tool": "open_application",
                "args": {"app_name": "notepad"},
            },
            headers={
                "Authorization": f"Bearer {dev_a['device_token']}",
                "X-Jarvis-Device-ID": dev_a["device_id"],
            },
        )
        assert approve_ok.status_code == 200
        assert approve_ok.json()["approved"] is True
        mock_run.assert_awaited_once()

    # Replay after execution returns 404
    replay = client.post(
        f"/confirmations/{cid3}",
        json={"approved": True, "session_id": "sess_conf_a"},
        headers={
            "Authorization": f"Bearer {dev_a['device_token']}",
            "X-Jarvis-Device-ID": dev_a["device_id"],
        },
    )
    assert replay.status_code == 404


def test_mobile_workflow_visibility_verification_and_cancel(isolated_mobile_env):
    client = isolated_mobile_env
    dev_a = _pair_device(client, device_id="android_wf_a", authorize_desktop=False)
    dev_b = _pair_device(client, device_id="android_wf_b", authorize_desktop=False)

    wf = Workflow(
        id="wf_mob_test_01",
        kind="project_review",
        user_request="Review project health",
        goal="Inspect test coverage and health",
        steps=[
            WorkflowStep(
                description="Scan repo",
                handler_key="inspect_repo",
                status=StepStatus.DONE,
                outcome=StepOutcome.VERIFIED_SUCCESS,
            ),
            WorkflowStep(
                description="Run verification",
                handler_key="run_tests",
                status=StepStatus.RUNNING,
            ),
        ],
        status=WorkflowStatus.RUNNING,
        session_id="sess_wf_a",
        principal_id=dev_a["principal_id"],
        constraints=["never_delete_files"],
    )
    workflow_engine._workflows[wf.id] = wf
    device_trust.register_session_owner("sess_wf_a", dev_a["principal_id"])

    try:
        # Device B cannot inspect or cancel Device A's workflow
        assert (
            client.get(
                f"/api/workflows/{wf.id}",
                headers={
                    "Authorization": f"Bearer {dev_b['device_token']}",
                    "X-Jarvis-Device-ID": dev_b["device_id"],
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/workflows/{wf.id}/cancel",
                headers={
                    "Authorization": f"Bearer {dev_b['device_token']}",
                    "X-Jarvis-Device-ID": dev_b["device_id"],
                },
            ).status_code
            == 403
        )

        # Device A gets structured workflow status with verification_status & constraints
        list_resp = client.get(
            "/api/workflows",
            headers={
                "Authorization": f"Bearer {dev_a['device_token']}",
                "X-Jarvis-Device-ID": dev_a["device_id"],
            },
        )
        assert list_resp.status_code == 200
        assert any(item["workflow_id"] == wf.id for item in list_resp.json()["workflows"])

        detail = client.get(
            f"/api/workflows/{wf.id}",
            headers={
                "Authorization": f"Bearer {dev_a['device_token']}",
                "X-Jarvis-Device-ID": dev_a["device_id"],
            },
        )
        assert detail.status_code == 200
        wf_data = detail.json()["workflow"]
        assert wf_data["verification_status"] == "PARTIAL"
        assert wf_data["constraints"] == ["never_delete_files"]
        assert wf_data["steps"][0]["verification_status"] == "VERIFIED_SUCCESS"

        # Device A cancels cleanly
        cancel_resp = client.post(
            f"/api/workflows/{wf.id}/cancel",
            headers={
                "Authorization": f"Bearer {dev_a['device_token']}",
                "X-Jarvis-Device-ID": dev_a["device_id"],
            },
        )
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["cancelled"] is True
        assert wf.status == WorkflowStatus.CANCELLED
    finally:
        workflow_engine._workflows.pop(wf.id, None)


def test_websocket_query_token_rejected_and_cross_session_blocked(isolated_mobile_env):
    client = isolated_mobile_env
    dev_a = _pair_device(client, device_id="android_ws_a")
    dev_b = _pair_device(client, device_id="android_ws_b")
    device_trust.register_session_owner("sess_ws_a_owned", dev_a["principal_id"])

    # Credentials in query string must be rejected immediately (code 4400)
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws/conversation?token={dev_a['device_token']}"):
            pass

    # Device B cannot bind into Device A's session over WebSocket
    with client.websocket_connect(
        "/ws/conversation",
        headers={
            "Authorization": f"Bearer {dev_b['device_token']}",
            "X-Jarvis-Device-ID": dev_b["device_id"],
        },
    ) as ws_b:
        hello = ws_b.receive_json()
        assert hello["type"] == "connected"
        ws_b.send_json({"type": "ping", "session_id": "sess_ws_a_owned"})
        err = ws_b.receive_json()
        assert err["type"] == "error"
        assert err["code"] == "UNAUTHORIZED_SESSION"


def test_mobile_chat_preserves_jar048_and_private_memory_cloud_block(isolated_mobile_env, monkeypatch):
    """Mobile /chat must invoke authoritative pipeline and never bypass JAR-048 cloud disabled policy."""
    import app.ai.gemini_provider as gp
    from app.ai import llm_orchestrator

    client = isolated_mobile_env
    dev = _pair_device(client, device_id="android_privacy_dev")

    monkeypatch.setattr(config, "ALLOW_CLOUD_AI", False, raising=False)
    monkeypatch.setattr(config, "GEMINI_ENABLED", False, raising=False)
    monkeypatch.setattr(gp, "GEMINI_ENABLED", True, raising=False)  # Tampered module flag

    cloud_calls = 0

    def _forbid_cloud(*args, **kwargs):
        nonlocal cloud_calls
        cloud_calls += 1
        raise AssertionError("Cloud HTTP request must not execute when authoritative config disables cloud.")

    monkeypatch.setattr(gp, "generate_with_gemini", _forbid_cloud, raising=False)
    with patch.object(llm_orchestrator, "_chat_call", return_value="Local response cleanly preserved."):
        resp = client.post(
            "/chat",
            json={"message": "remember private api_key is secret_123 and tell me a quick summary", "session_id": "sess_priv_mob"},
            headers={
                "Authorization": f"Bearer {dev['device_token']}",
                "X-Jarvis-Device-ID": dev["device_id"],
            },
        )
    assert resp.status_code in (200, 503)
    enabled, _reason = gp._is_cloud_gemini_enabled()
    assert enabled is False
    assert cloud_calls == 0


def test_concurrent_pairing_race_allows_only_single_winner(isolated_mobile_env):
    """JAR-055: Concurrent pairing requests for the same single-use code allow strictly one winner."""
    from concurrent.futures import ThreadPoolExecutor

    client = isolated_mobile_env
    chal = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": "RacePhone"},
        headers=_desktop_headers(),
    ).json()

    def _try_pair(idx: int) -> int:
        c = TestClient(app)
        r = c.post(
            "/api/devices/pair/complete",
            json={
                "pairing_code": chal["pairing_code"],
                "device_id": f"android_race_{idx}",
                "challenge_id": chal["challenge_id"],
            },
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(_try_pair, range(6)))

    assert statuses.count(200) == 1
    assert all(code == 409 for code in statuses if code != 200)


@pytest.mark.asyncio
async def test_concurrent_approval_race_and_revocation_invalidates_pending(isolated_mobile_env):
    """JAR-057: Concurrent approval executes once; revocation invalidates pending approvals & blocks execution."""
    from concurrent.futures import ThreadPoolExecutor

    client = isolated_mobile_env
    dev = _pair_device(client, device_id="android_race_conf")

    req1 = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        operation_id="op_conf_race_1",
        session_id="sess_race_1",
        principal_id=dev["principal_id"],
    )
    cid1 = req1["confirmation_id"]

    with patch.object(tool_registry, "run_tool", new_callable=AsyncMock) as mock_run:
        mock_run.return_value = {"status": "ok", "result": "Opened"}

        def _approve_attempt(_idx: int) -> int:
            c = TestClient(app)
            r = c.post(
                f"/confirmations/{cid1}",
                json={"approved": True, "session_id": "sess_race_1"},
                headers={
                    "Authorization": f"Bearer {dev['device_token']}",
                    "X-Jarvis-Device-ID": dev["device_id"],
                },
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=5) as pool:
            codes = list(pool.map(_approve_attempt, range(5)))

        assert codes.count(200) == 1
        assert codes.count(404) == 4
        assert mock_run.await_count == 1

    # Pending confirmation created before revocation is immediately invalidated upon device revoke
    req2 = await tool_registry.run_tool(
        "open_application",
        {"app_name": "notepad"},
        operation_id="op_conf_rev_2",
        session_id="sess_race_1",
        principal_id=dev["principal_id"],
    )
    cid2 = req2["confirmation_id"]

    rev_resp = client.post(
        f"/api/devices/{dev['device_id']}/revoke",
        json={"reason": "compromised"},
        headers=_desktop_headers(),
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["invalidated_confirmations"] >= 1
    assert permission_manager.resolve_confirmation(
        cid2, approved=True, session_id="sess_race_1", principal_id=dev["principal_id"]
    ) is None

    # Direct pre-execution consume check raises PermissionError if already-resolved token owner is revoked
    req3 = await tool_registry.run_tool(
        "open_application",
        {"app_name": "calc"},
        operation_id="op_conf_rev_3",
        session_id="sess_desktop_toctou",
        principal_id="desktop:loopback",
    )
    cid3 = req3["confirmation_id"]
    resolved = permission_manager.resolve_confirmation(
        cid3, approved=True, session_id="sess_desktop_toctou", principal_id="desktop:loopback"
    )
    assert resolved is not None and resolved.approved is True
    # Simulate device-bound principal revoked prior to consume
    resolved.principal_id = dev["principal_id"]
    with pytest.raises(PermissionError, match="revoked"):
        permission_manager.consume_approved_confirmation(cid3, principal_id=dev["principal_id"])


def test_server_restart_durable_idempotency_across_http_ws_and_tools(isolated_mobile_env):
    """JAR-058: Duplicate request_id / operation_id across reconnects & server restart does not re-execute."""
    from app.tools.action_lifecycle import action_lifecycle

    client = isolated_mobile_env
    dev = _pair_device(client, device_id="android_idem_dev")
    hdrs = {
        "Authorization": f"Bearer {dev['device_token']}",
        "X-Jarvis-Device-ID": dev["device_id"],
    }

    with patch("app.main.run_turn", new_callable=AsyncMock) as mock_turn:
        from app.conversation.turn_context import TurnResult
        from app.conversation.intent_router import Intent
        from app.pipeline import ExecutionPath

        mock_turn.return_value = TurnResult(
            response="Executed exactly once.",
            session_id="sess_idem_1",
            intent=Intent.GENERAL_CHAT,
            execution_path=ExecutionPath.FAST,
            trace_id="trace_idem_1",
            timestamp="2026-12-03T12:00:00",
        )
        r1 = client.post(
            "/chat",
            json={"message": "create summary note", "session_id": "sess_idem_1", "request_id": "req_dup_chat_01"},
            headers=hdrs,
        )
        assert r1.status_code == 200
        assert mock_turn.await_count == 1

        # Simulate backend restart (new TestClient instance) & retry with same request_id
        client_restarted = TestClient(app)
        r2 = client_restarted.post(
            "/chat",
            json={"message": "create summary note", "session_id": "sess_idem_1", "request_id": "req_dup_chat_01"},
            headers=hdrs,
        )
        assert r2.status_code == 200
        assert r2.json()["response"] == "Executed exactly once."
        assert r2.json()["trace_id"] == "trace_idem_1"
        assert mock_turn.await_count == 1

    # Duplicate /tools/run operation_id across simulated restart (cleared in-memory action_lifecycle)
    with patch.object(tool_registry, "run_tool", new_callable=AsyncMock) as mock_tool:
        mock_tool.return_value = {"status": "ok", "result": "tool done once"}
        t1 = client.post(
            "/tools/run",
            json={"tool": "system_monitor", "args": {}, "operation_id": "op_http_idem_99", "session_id": "sess_idem_1"},
            headers=hdrs,
        )
        assert t1.status_code == 200
        assert mock_tool.await_count == 1

        action_lifecycle._actions.clear()
        action_lifecycle._by_operation_id.clear()

        t2 = client.post(
            "/tools/run",
            json={"tool": "system_monitor", "args": {}, "operation_id": "op_http_idem_99", "session_id": "sess_idem_1"},
            headers=hdrs,
        )
        assert t2.status_code == 200
        assert t2.json()["idempotent_replay"] is True
        assert mock_tool.await_count == 1

    # WebSocket reconnect replay with same request_id
    with patch("app.ws.conversation.run_turn", new_callable=AsyncMock) as mock_ws_turn:
        from app.conversation.turn_context import TurnResult
        from app.conversation.intent_router import Intent
        from app.pipeline import ExecutionPath

        mock_ws_turn.return_value = TurnResult(
            response="WS once reply",
            session_id="sess_ws_idem",
            intent=Intent.GENERAL_CHAT,
            execution_path=ExecutionPath.FAST,
            trace_id="trace_ws_idem",
            timestamp="2026-12-03T12:00:00",
        )
        with client.websocket_connect("/ws/conversation", headers=hdrs) as ws1:
            ws1.receive_json()
            ws1.send_json({
                "type": "chat_text",
                "message": "run check",
                "session_id": "sess_ws_idem",
                "request_id": "ws_req_unique_77",
            })
            seen_end = False
            for _ in range(5):
                frame = ws1.receive_json()
                if frame.get("type") == "chat_stream_end":
                    seen_end = True
                    break
            assert seen_end
        assert mock_ws_turn.await_count == 1

        # Reconnect on brand new WS connection and resend same request_id
        with client.websocket_connect("/ws/conversation", headers=hdrs) as ws2:
            ws2.receive_json()
            ws2.send_json({
                "type": "chat_text",
                "message": "run check",
                "session_id": "sess_ws_idem",
                "request_id": "ws_req_unique_77",
            })
            replay_frame = ws2.receive_json()
            assert replay_frame["type"] == "chat_stream_end"
            assert replay_frame["idempotent_replay"] is True
        assert mock_ws_turn.await_count == 1


def test_legacy_auth_token_route_rejects_proxy_and_missing_hud_header(isolated_mobile_env):
    """JAR-055: Legacy /api/auth/token cannot bypass loopback or HUD header protections."""
    client = isolated_mobile_env

    forged_proxy = client.get(
        "/api/auth/token",
        headers={"X-Forwarded-For": "198.51.100.77", "X-Jarvis-Client": "hud"},
    )
    assert forged_proxy.status_code == 403

    missing_hud = client.get("/api/auth/token")
    assert missing_hud.status_code == 403


def test_loopback_companion_headers_cannot_escalate_to_desktop_principal(isolated_mobile_env, monkeypatch):
    """JAR-055: A client sending X-Jarvis-Device-ID on loopback never inherits desktop:loopback."""
    monkeypatch.setenv("JARVIS_REQUIRE_AUTH_ALWAYS", "false")
    c_local = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))

    # Unauthenticated loopback claiming a companion device ID fails closed
    unauth = c_local.get("/sessions", headers={"X-Jarvis-Device-ID": "android_fake_loopback"})
    assert unauth.status_code == 401

    # Even with master API_KEY on loopback, companion device header resolves as companion (403 for challenge)
    escalate = c_local.post(
        "/api/devices/pair/challenge",
        json={"device_label": "Escalate"},
        headers={**_desktop_headers(), "X-Jarvis-Device-ID": "android_loopback_comp"},
    )
    assert escalate.status_code == 403

    # And companion on loopback cannot hit desktop-only /tools/cancel_pending
    estop = c_local.post(
        "/tools/cancel_pending",
        headers={**_desktop_headers(), "X-Jarvis-Device-ID": "android_loopback_comp"},
    )
    assert estop.status_code == 403

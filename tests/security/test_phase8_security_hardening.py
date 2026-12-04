"""
Batch 8.1 Security & Authorization Hardening Verification Suite (Tasks B–F).

Covers:
  - Cross-transport REST <-> WebSocket idempotency & payload conflict rejection
  - Server crash / restart 'indeterminate' state & bounded idempotency pruning
  - Dispatch-boundary revocation race protection
  - Reverse-proxy loopback boundary & HTTP/WS forwarding header parity
  - JAR-048 private-context fail-closed cloud blocking & audit secret redaction
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def isolated_p8_sec(tmp_path, monkeypatch):
    db_file = str(tmp_path / "p8_sec.db")
    monkeypatch.setenv("JARVIS_DB_PATH", db_file)
    monkeypatch.setenv("JARVIS_ENABLE_LAN", "false")
    monkeypatch.setenv("JARVIS_API_KEY", "phase8_sec_api_key_at_least_16")
    monkeypatch.delenv("JARVIS_BEHIND_REVERSE_PROXY", raising=False)
    monkeypatch.delenv("JARVIS_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("JARVIS_DESKTOP_ADMIN_TOKEN", raising=False)

    import app.config as cfg
    from app.memory import memory, project_memory
    from app.core import device_trust
    from app.tools.permissions import permission_manager
    from app.tools.action_lifecycle import action_lifecycle
    import app.main as app_main

    old_cfg_db, old_mem_db, old_pm_db, old_key = cfg.DB_PATH, memory.DB_PATH, project_memory.DB_PATH, cfg.API_KEY
    cfg.DB_PATH = db_file
    memory.DB_PATH = db_file
    project_memory.DB_PATH = db_file
    cfg.API_KEY = "phase8_sec_api_key_at_least_16"
    app_main.API_KEY = "phase8_sec_api_key_at_least_16"
    monkeypatch.setattr(app_main, "start_agent", lambda: None)
    monkeypatch.setattr(app_main, "stop_agent", lambda: None)

    device_trust._SCHEMA_INITIALIZED_DBS.clear()
    device_trust._WAL_CONFIGURED_DBS.clear()
    memory._MEMORY_WAL_DBS.clear()
    permission_manager._pending.clear()
    action_lifecycle._actions.clear()
    action_lifecycle._by_operation_id.clear()
    device_trust.init_device_trust_tables()
    memory.init_db()

    with TestClient(app_main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        yield client, device_trust, cfg

    cfg.DB_PATH, memory.DB_PATH, project_memory.DB_PATH, cfg.API_KEY = old_cfg_db, old_mem_db, old_pm_db, old_key


def _pair_dev(client, dev_id="p8_dev_1"):
    ch = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": dev_id},
        headers={"Authorization": "Bearer phase8_sec_api_key_at_least_16"},
    ).json()
    paired = client.post(
        "/api/devices/pair/complete",
        json={"pairing_code": ch["pairing_code"], "device_id": dev_id, "device_name": dev_id},
    ).json()
    return {
        "device_id": dev_id,
        "principal_id": paired["principal_id"],
        "headers": {"Authorization": f"Bearer {paired['device_token']}", "X-Jarvis-Device-ID": dev_id},
    }


def test_task_b_cross_transport_chat_idempotency_and_payload_conflict(isolated_p8_sec):
    client, device_trust, _ = isolated_p8_sec
    dev = _pair_dev(client, "p8_xt_dev1")
    dev2 = _pair_dev(client, "p8_xt_dev2")

    from app.pipeline import ChatResponse
    from app.conversation.intent_router import Intent

    calls = {"n": 0}

    async def fake_turn(req, **kwargs):
        calls["n"] += 1
        return ChatResponse(
            response=f"Reply #{calls['n']}: {req.message}",
            session_id=req.session_id,
            intent=Intent.GENERAL_CHAT,
            timestamp="2026-12-04T00:00:00",
        )

    with patch("app.main.run_turn", side_effect=fake_turn), patch("app.ws.conversation.run_turn", side_effect=fake_turn):
        # 1. REST /chat executes once for (dev, sess_1, req_cross_1)
        r1 = client.post(
            "/chat",
            json={"message": "check status", "session_id": "sess_xt_1", "request_id": "req_cross_1"},
            headers=dev["headers"],
        )
        assert r1.status_code == 200
        assert calls["n"] == 1

        # 2. Same request_id & identical payload over WebSocket replays cached REST response (0 re-execution!)
        with client.websocket_connect("/ws/conversation", headers=dev["headers"]) as ws:
            _ = ws.receive_json()
            ws.send_json({
                "type": "chat_text",
                "message": "check status",
                "session_id": "sess_xt_1",
                "request_id": "req_cross_1",
            })
            frame = ws.receive_json()
            assert frame["type"] == "chat_stream_end"
            assert frame["idempotent_replay"] is True
            assert frame["response"] == "Reply #1: check status"
        assert calls["n"] == 1

        # 3. Reusing same request_id with modified message rejects cleanly (HTTP 409 + WS IDEMPOTENCY_CONFLICT)
        r_conflict = client.post(
            "/chat",
            json={"message": "DELETE EVERYTHING", "session_id": "sess_xt_1", "request_id": "req_cross_1"},
            headers=dev["headers"],
        )
        assert r_conflict.status_code == 409
        with client.websocket_connect("/ws/conversation", headers=dev["headers"]) as ws:
            _ = ws.receive_json()
            ws.send_json({
                "type": "chat_text",
                "message": "DIFFERENT PAYLOAD",
                "session_id": "sess_xt_1",
                "request_id": "req_cross_1",
            })
            err = ws.receive_json()
            assert err["type"] == "error"
            assert err["code"] == "IDEMPOTENCY_CONFLICT"

        # 4. Different session OR different principal using same request_id runs independently
        r_diff_sess = client.post(
            "/chat",
            json={"message": "check status", "session_id": "sess_xt_2", "request_id": "req_cross_1"},
            headers=dev["headers"],
        )
        assert r_diff_sess.status_code == 200
        assert calls["n"] == 2

        r_diff_dev = client.post(
            "/chat",
            json={"message": "check status", "session_id": "sess_dev2_1", "request_id": "req_cross_1"},
            headers=dev2["headers"],
        )
        assert r_diff_dev.status_code == 200
        assert calls["n"] == 3


def test_task_b_tools_run_payload_conflict_rejected(isolated_p8_sec):
    client, _, _ = isolated_p8_sec
    dev = _pair_dev(client, "p8_tool_dev")
    from app.tools.tool_registry import tool_registry

    with patch.object(tool_registry, "run_tool", new_callable=AsyncMock) as mtool:
        mtool.return_value = {"status": "ok", "result": "safe out"}
        r1 = client.post(
            "/tools/run",
            json={"tool": "system_monitor", "args": {"detail": "cpu"}, "operation_id": "op_c_1", "session_id": "s_t1"},
            headers=dev["headers"],
        )
        assert r1.status_code == 200
        assert mtool.await_count == 1

        # Reusing op_c_1 with tampered args must return 409 Conflict
        r2 = client.post(
            "/tools/run",
            json={"tool": "system_monitor", "args": {"detail": "tampered"}, "operation_id": "op_c_1", "session_id": "s_t1"},
            headers=dev["headers"],
        )
        assert r2.status_code == 409
        assert mtool.await_count == 1


def test_task_c_crash_recovery_indeterminate_blocks_auto_replay_and_bounded_prune(isolated_p8_sec):
    client, device_trust, _ = isolated_p8_sec
    dev = _pair_dev(client, "p8_crash_dev")

    scope = device_trust.build_idempotency_scope_key("tools:run", device_id=dev["device_id"], session_id="s_crash")
    p_hash = device_trust.compute_idempotency_payload_hash(
        "tools:run", {"tool": "system_monitor", "args": {}}, session_id="s_crash"
    )
    # Simulate an interrupted row from an earlier server boot_id stuck in 'running'
    conn = device_trust._get_connection()
    conn.execute(
        """
        INSERT INTO request_idempotency (
            principal_id, endpoint, request_id, status, response_json,
            payload_hash, device_id, session_id, logical_operation, is_mutating, boot_id,
            created_at, updated_at
        ) VALUES (?, ?, ?, 'running', NULL, ?, ?, ?, 'tools:run', 1, 'old_dead_boot',
                  '2026-12-04T00:00:00+00:00', '2026-12-04T00:00:00+00:00')
        """,
        (dev["principal_id"], scope, "op_crashed_99", p_hash, dev["device_id"], "s_crash"),
    )
    conn.commit()
    conn.close()

    recovered = device_trust.recover_stale_idempotency_records()
    assert recovered >= 1

    # Retrying the crashed mutating operation MUST NOT silently re-execute
    r_retry = client.post(
        "/tools/run",
        json={"tool": "system_monitor", "args": {}, "operation_id": "op_crashed_99", "session_id": "s_crash"},
        headers=dev["headers"],
    )
    assert r_retry.status_code == 409
    assert "indeterminate" in r_retry.json()["detail"].lower()

    # Pruning completed rows never deletes recent 'indeterminate' safety row
    pruned = device_trust.prune_idempotency_records(max_rows=5, retention_seconds=3600)
    assert isinstance(pruned, int)
    st, _ = device_trust.begin_idempotent_request(
        dev["principal_id"], scope, "op_crashed_99", payload_hash=p_hash
    )
    assert st == "indeterminate"


@pytest.mark.asyncio
async def test_task_d_dispatch_boundary_blocks_revoked_device_before_handler(isolated_p8_sec):
    _, device_trust, _ = isolated_p8_sec
    client, _, _ = isolated_p8_sec
    dev = _pair_dev(client, "p8_disp_rev")

    from app.tools.tool_registry import tool_registry

    called = {"n": 0}
    orig_spec = tool_registry.get("system_monitor")
    orig_handler = orig_spec.handler

    def spy_handler(*args, **kwargs):
        called["n"] += 1
        return {"status": "ok"}

    orig_spec.handler = spy_handler
    try:
        # Revoke right before dispatch
        device_trust.revoke_device("p8_disp_rev", reason="pre_dispatch_revoke")
        res = await tool_registry.run_tool(
            "system_monitor",
            {},
            auto_approved=True,
            session_id="sess_disp",
            principal_id=dev["principal_id"],
        )
        assert res["status"] == "unauthorized"
        assert called["n"] == 0
    finally:
        orig_spec.handler = orig_handler


def test_task_e_reverse_proxy_loopback_isolation_and_ws_parity(isolated_p8_sec, monkeypatch):
    client, _, _ = isolated_p8_sec

    # 1. Proxy headers (Via, Forwarded: for=127.0.0.1, X-Forwarded-Proto) block unauthenticated loopback
    for hdr in (
        {"Via": "1.1 caddy"},
        {"Forwarded": "for=127.0.0.1;proto=https"},
        {"X-Forwarded-Proto": "https"},
        {"X-Real-IP": "127.0.0.1"},
    ):
        r_tok = client.get("/api/auth/token", headers={**hdr, "X-Jarvis-Client": "hud"})
        assert r_tok.status_code == 403
        r_pair = client.post(
            "/api/devices/pair/challenge",
            json={"device_label": "EvilProxy"},
            headers={"Authorization": "Bearer phase8_sec_api_key_at_least_16", **hdr},
        )
        assert r_pair.status_code == 403

    # 2. In explicit proxy deployment mode (JARVIS_BEHIND_REVERSE_PROXY=true), even stripped proxy traffic on 127.0.0.1 fails closed
    monkeypatch.setenv("JARVIS_BEHIND_REVERSE_PROXY", "true")
    r_unauth = client.get("/sessions")
    assert r_unauth.status_code == 401
    r_pair_no_admin = client.post(
        "/api/devices/pair/challenge",
        json={"device_label": "StrippedProxy"},
        headers={"Authorization": "Bearer phase8_sec_api_key_at_least_16"},
    )
    assert r_pair_no_admin.status_code == 403

    # 3. WS handshake in proxy mode / Via header enforces auth and refuses unauthenticated loopback
    from starlette.websockets import WebSocketDisconnect
    with client.websocket_connect("/ws/conversation", headers={"Via": "1.1 caddy"}) as ws:
        ws.send_json({"type": "ping"})
        err_frame = ws.receive_json()
        assert err_frame["type"] == "auth_error"
        assert err_frame["code"] == "AUTH_REQUIRED"
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()

    # 4. Authenticated API_KEY over Via proxy resolves as companion, NOT desktop:loopback (cannot access isolated desktop session)
    from app.core import device_trust
    device_trust.register_session_owner("desk_priv_sess", "desktop:loopback", isolated=True)
    with client.websocket_connect(
        "/ws/conversation",
        headers={"Via": "1.1 caddy", "Authorization": "Bearer phase8_sec_api_key_at_least_16", "X-Session-ID": "desk_priv_sess"},
    ) as ws_auth:
        err_sess = ws_auth.receive_json()
        assert err_sess["type"] == "error"
        assert err_sess["code"] == "UNAUTHORIZED_SESSION"


def test_task_f_secret_redaction_in_audit_and_cloud_failclosed(isolated_p8_sec, monkeypatch):
    client, _, _ = isolated_p8_sec
    from app.tools.action_lifecycle import redact_sensitive_data
    from app.ai import llm_orchestrator

    red = redact_sensitive_data({"api_key": "sk-supersecret1234567890", "note": "Bearer eyJhbGciOiJIUzI1NiJ9.abcdef"})
    assert "sk-supersecret" not in str(red)
    assert "eyJhbGciOi" not in str(red)

    cloud_hits = {"n": 0}
    monkeypatch.setattr(llm_orchestrator, "_chat_call", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(llm_orchestrator, "call_groq", lambda *a, **k: cloud_hits.__setitem__("n", cloud_hits["n"] + 1) or "x", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_fake_test_never_transmit")

    out = llm_orchestrator.call_llm_with_fallback(
        [{"role": "user", "content": "Private SSN record"}],
        local_only=True,
        privacy_classification="RESTRICTED",
    )
    assert cloud_hits["n"] == 0
    assert isinstance(out, str)


def test_jar067_retention_over_2000_preserves_indeterminate_and_consumes_confirmations(isolated_p8_sec, monkeypatch):
    """JAR-067: >2000 completed rows trigger LRU prune watermark without evicting 'indeterminate' or allowing confirmation replay."""
    client, device_trust, cfg = isolated_p8_sec
    from app.tools.permissions import permission_manager
    import app.pipeline as pl

    monkeypatch.setattr(pl, "ask_ollama", lambda *a, **kw: "Synthetic offline chat reply")
    desk_hdr = {"Authorization": f"Bearer {cfg.API_KEY}"}
    mob_hdr = _pair_dev(client, "p8_sec_dev")["headers"]

    device_trust.init_device_trust_tables()
    conn = device_trust._get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        for idx in range(2005):
            conn.execute(
                """
                INSERT INTO request_idempotency (
                    principal_id, endpoint, request_id, status, response_json,
                    payload_hash, device_id, session_id, logical_operation, is_mutating, boot_id,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 'completed', '{"ok": true}', ?, 'p8_sec_dev', 's1', 'chat:turn', 1, 'oldboot', ?, ?)
                """,
                ("device:companion:p8_sec_dev", "chat:turn|p8_sec_dev|s1", f"bulk_{idx:04d}", f"h{idx}", "2026-12-01T00:00:00", f"2026-12-01T00:{idx // 60:02d}:{idx % 60:02d}"),
            )
        conn.execute(
            """
            INSERT INTO request_idempotency (
                principal_id, endpoint, request_id, status, response_json,
                payload_hash, device_id, session_id, logical_operation, is_mutating, boot_id,
                created_at, updated_at
            ) VALUES ('device:companion:p8_sec_dev', 'chat:turn|p8_sec_dev|s1', 'indet_keep_forever', 'indeterminate',
                      '{"reason":"crash"}', 'hindet', 'p8_sec_dev', 's1', 'chat:turn', 1, 'priorboot', '2026-01-01T00:00:00', '2026-01-01T00:00:00')
            """
        )
        conn.commit()
    finally:
        conn.close()

    pruned = device_trust.prune_idempotency_records(max_rows=2000, retention_seconds=3600)
    assert pruned >= 5
    ret = device_trust.get_idempotency_retention_status()
    assert ret["indeterminate_rows"] == 1
    assert ret["prune_watermark"] is not None

    # Even though 'indet_keep_forever' is from 2026-01-01 (> 24h old), replaying MUST stay indeterminate
    state_indet, _ = device_trust.begin_idempotent_request(
        "device:companion:p8_sec_dev",
        "chat:turn|p8_sec_dev|s1",
        "indet_keep_forever",
        payload_hash="hindet",
    )
    assert state_indet == "indeterminate"

    # Cross-session / cross-device isolation using identical request_id
    r_sess_a = client.post("/chat", json={"message": "hi a", "session_id": "s_iso_a", "request_id": "shared_id_1"}, headers=mob_hdr)
    r_sess_b = client.post("/chat", json={"message": "hi b", "session_id": "s_iso_b", "request_id": "shared_id_1"}, headers=mob_hdr)
    assert r_sess_a.status_code == 200 and r_sess_b.status_code == 200

    # Confirm single-use confirmation consumption on /confirmations/{id} resolution path (JAR-068 / JAR-046)
    permission_manager._pending.clear()
    r_conf = client.post(
        "/tools/run",
        json={"tool": "open_website", "args": {"url": "https://example.com"}, "operation_id": "conf_op_1", "session_id": "desk_conf_s1"},
        headers=desk_hdr,
    )
    assert r_conf.status_code == 200
    conf_data = r_conf.json()
    assert conf_data["status"] == "pending_confirmation"
    cid = conf_data["confirmation_id"]
    with patch("app.tools.tool_registry.tool_registry.run_tool", new=AsyncMock(return_value={"status": "ok"})):
        r_res1 = client.post(f"/confirmations/{cid}", json={"approved": True, "session_id": "desk_conf_s1"}, headers=desk_hdr)
        assert r_res1.status_code == 200
        # Replay of same confirmation_id must fail cleanly (single-use consumed!)
        r_res2 = client.post(f"/confirmations/{cid}", json={"approved": True, "session_id": "desk_conf_s1"}, headers=desk_hdr)
        assert r_res2.status_code in (404, 409)
        assert permission_manager.get_pending(cid).consumed is True

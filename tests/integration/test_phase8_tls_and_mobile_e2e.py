"""
Batch 8.2 End-to-End Loopback TLS (HTTPS + WSS) & Fail-Closed Transport Verification (Tasks G–I).

Uses a temporary synthetic self-signed certificate generated via Git OpenSSL inside tmp_path
and an isolated Uvicorn subprocess bound strictly to 127.0.0.1 with an ephemeral port.
"""

from __future__ import annotations

import hmac
import hashlib
import json
import os
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
import websockets

ROOT = Path(__file__).resolve().parent.parent.parent
OPENSSL_BIN = r"C:\Program Files\Git\usr\bin\openssl.exe"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _gen_cert(tmp_dir: Path, name: str, san: str) -> tuple[Path, Path]:
    cert_p = tmp_dir / f"{name}.crt"
    key_p = tmp_dir / f"{name}.key"
    cnf_p = tmp_dir / f"{name}.cnf"
    cnf_p.write_text(
        "[req]\n"
        "distinguished_name=dn\n"
        "x509_extensions=v3_req\n"
        "prompt=no\n"
        "[dn]\n"
        "CN=jarvis-test.local\n"
        "[v3_req]\n"
        f"subjectAltName={san}\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            OPENSSL_BIN,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-sha256",
            "-days",
            "2",
            "-nodes",
            "-keyout",
            str(key_p),
            "-out",
            str(cert_p),
            "-config",
            str(cnf_p),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    return cert_p, key_p


def test_task_g_tls_config_validation_fails_closed(tmp_path, monkeypatch):
    import app.config as cfg

    cert_p = tmp_path / "c.crt"
    key_p = tmp_path / "k.key"
    cert_p.write_text("dummy", encoding="utf-8")
    key_p.write_text("dummy", encoding="utf-8")

    # Partial cert without key fails closed
    monkeypatch.setenv("JARVIS_ENABLE_TLS", "false")
    monkeypatch.setenv("JARVIS_TLS_CERTFILE", str(cert_p))
    monkeypatch.delenv("JARVIS_TLS_KEYFILE", raising=False)
    with pytest.raises(ValueError, match="together"):
        cfg.get_tls_config()

    # ENABLE_TLS=true without cert/key fails closed
    monkeypatch.setenv("JARVIS_ENABLE_TLS", "true")
    monkeypatch.delenv("JARVIS_TLS_CERTFILE", raising=False)
    monkeypatch.delenv("JARVIS_TLS_KEYFILE", raising=False)
    with pytest.raises(ValueError, match="unset"):
        cfg.get_tls_config()

    # Missing cert file on disk fails closed
    monkeypatch.setenv("JARVIS_TLS_CERTFILE", str(tmp_path / "missing.crt"))
    monkeypatch.setenv("JARVIS_TLS_KEYFILE", str(key_p))
    with pytest.raises(ValueError, match="does not exist"):
        cfg.get_tls_config()

    # REQUIRE_TLS_FOR_REMOTE with ENABLE_LAN=true & no TLS/proxy fails closed
    monkeypatch.setenv("JARVIS_ENABLE_TLS", "false")
    monkeypatch.delenv("JARVIS_TLS_CERTFILE", raising=False)
    monkeypatch.delenv("JARVIS_TLS_KEYFILE", raising=False)
    monkeypatch.setenv("JARVIS_ENABLE_LAN", "true")
    monkeypatch.setenv("JARVIS_REQUIRE_TLS_FOR_REMOTE", "true")
    monkeypatch.setenv("JARVIS_BEHIND_REVERSE_PROXY", "false")
    with pytest.raises(ValueError, match="JARVIS_REQUIRE_TLS_FOR_REMOTE"):
        cfg.get_tls_config()

    # Valid cert+key succeeds
    monkeypatch.setenv("JARVIS_ENABLE_TLS", "true")
    monkeypatch.setenv("JARVIS_TLS_CERTFILE", str(cert_p))
    monkeypatch.setenv("JARVIS_TLS_KEYFILE", str(key_p))
    res = cfg.get_tls_config()
    assert res["enabled"] is True
    assert res["certfile"] == str(cert_p)
    assert res["keyfile"] == str(key_p)


@pytest.mark.skipif(not Path(OPENSSL_BIN).exists(), reason="OpenSSL binary not installed")
@pytest.mark.asyncio
async def test_task_g_h_i_live_loopback_https_and_wss_e2e(tmp_path):
    cert_good, key_good = _gen_cert(tmp_path, "good", "IP:127.0.0.1,DNS:localhost")
    cert_badhost, key_badhost = _gen_cert(tmp_path, "badhost", "DNS:wronghost.invalid")

    db_file = str(tmp_path / "p8_tls_e2e.db")
    port = _free_port()
    api_key = "phase8_tls_e2e_key_16_chars"

    env = os.environ.copy()
    env["JARVIS_DB_PATH"] = db_file
    env["JARVIS_ENABLE_LAN"] = "false"
    env["JARVIS_API_KEY"] = api_key
    env["JARVIS_ENABLE_TLS"] = "true"
    env["JARVIS_TLS_CERTFILE"] = str(cert_good)
    env["JARVIS_TLS_KEYFILE"] = str(key_good)
    env["JARVIS_BACKEND_PORT"] = str(port)

    # Boot real uvicorn HTTPS/WSS server on loopback (voice agent disabled via env or minimal fast start)
    srv_code = (
        "import uvicorn, os, ollama, app.config as c, app.memory.memory as mem, app.memory.project_memory as pm, app.pipeline as pl, app.main as m; "
        f"c.DB_PATH = mem.DB_PATH = pm.DB_PATH = {db_file!r}; "
        "m.start_agent = lambda: None; m.stop_agent = lambda: None; "
        "pl.ask_ollama = lambda *a, **kw: 'TLS synthetic reply'; "
        "ollama.chat = lambda *a, **kw: {'message': {'content': 'TLS synthetic reply'}}; "
        "ollama.Client.chat = lambda self, *a, **kw: {'message': {'content': 'TLS synthetic reply'}}; "
        f"uvicorn.run(m.app, host='127.0.0.1', port={port}, ssl_certfile={str(cert_good)!r}, ssl_keyfile={str(key_good)!r}, log_level='info')"
    )
    log_out = tmp_path / "srv.log"
    log_f = open(log_out, "wb")
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        cwd=str(ROOT),
        env=env,
        stdout=log_f,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    base_url = f"https://127.0.0.1:{port}"
    ws_url = f"wss://127.0.0.1:{port}/ws/conversation"
    ssl_ctx = ssl.create_default_context(cafile=str(cert_good))

    try:
        # Wait for TLS server readiness
        ready = False
        deadline = time.perf_counter() + 25.0
        while time.perf_counter() < deadline:
            if proc.poll() is not None:
                break
            try:
                async with httpx.AsyncClient(verify=ssl_ctx, timeout=5.0) as c:
                    r = await c.get(f"{base_url}/api/version")
                    if r.status_code == 200:
                        ready = True
                        break
            except Exception:
                await __import__("asyncio").sleep(0.3)
        assert ready, f"HTTPS Uvicorn server did not become ready. Log:\n{log_out.read_text(encoding='utf-8', errors='ignore')}"

        # 1. Untrusted self-signed cert MUST fail TLS verification cleanly (Task H)
        with pytest.raises((httpx.ConnectError, ssl.SSLError, Exception)):
            async with httpx.AsyncClient(verify=True, timeout=2.0) as untrusted:
                await untrusted.get(f"{base_url}/status")

        # 2. Wrong CA / Hostname mismatch MUST fail verification cleanly (Task H)
        bad_ctx = ssl.create_default_context(cafile=str(cert_badhost))
        with pytest.raises((httpx.ConnectError, ssl.SSLError, Exception)):
            async with httpx.AsyncClient(verify=bad_ctx, timeout=2.0) as mismatch_c:
                await mismatch_c.get(f"{base_url}/status")

        # 3. Full trusted HTTPS + WSS lifecycle (Task I)
        async with httpx.AsyncClient(verify=ssl_ctx, timeout=10.0) as c:
            desk_hdr = {"Authorization": f"Bearer {api_key}"}

            # Pairing challenge -> pairing complete
            ch = (await c.post(f"{base_url}/api/devices/pair/challenge", json={"device_label": "TLSPhone"}, headers=desk_hdr)).json()
            paired = (await c.post(
                f"{base_url}/api/devices/pair/complete",
                json={"pairing_code": ch["pairing_code"], "device_id": "tls_phone_1", "device_name": "Pixel"},
            )).json()
            assert paired["device_id"] == "tls_phone_1"
            mob_hdr = {"Authorization": f"Bearer {paired['device_token']}", "X-Jarvis-Device-ID": "tls_phone_1"}

            # Challenge-response identity proof (/api/auth/challenge)
            nonce = "tls_nonce_123"
            auth_ch = (await c.post(
                f"{base_url}/api/auth/challenge",
                json={"nonce": nonce, "device_id": "tls_phone_1"},
                headers=mob_hdr,
            )).json()
            assert "device_proof" in auth_ch
            challenge_key = hashlib.sha256(f"jarvis_challenge:{paired['device_token']}".encode("utf-8")).hexdigest()
            expected_hmac = hmac.new(
                challenge_key.encode("utf-8"),
                nonce.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            assert hmac.compare_digest(auth_ch["device_proof"], expected_hmac)

            # Fast deterministic chat over HTTPS + history + sessions + notes + reminders sync
            r_chat = await c.post(
                f"{base_url}/chat",
                json={"message": "hello", "session_id": "tls_mob_s1", "request_id": "tls_req_1"},
                headers=mob_hdr,
            )
            assert r_chat.status_code == 200
            r_hist = await c.get(f"{base_url}/history?session_id=tls_mob_s1&limit=10", headers=mob_hdr)
            assert r_hist.status_code == 200 and r_hist.json()["count"] >= 2
            r_sess = await c.get(f"{base_url}/sessions", headers=mob_hdr)
            assert any((s.get("id") or s.get("session_id")) == "tls_mob_s1" for s in r_sess.json()["sessions"])

            r_notes = await c.post(
                f"{base_url}/api/notes/sync",
                json={"notes": [{"id": "n_tls_1", "title": "TLS", "content": "Note ok", "created_at": "2026-12-04T00:00:00Z", "updated_at": "2026-12-04T00:00:00Z"}]},
                headers=mob_hdr,
            )
            assert r_notes.status_code == 200
            r_rem = await c.post(
                f"{base_url}/api/reminders/sync",
                json={"reminders": [{"id": "r_tls_1", "title": "TLS Rem", "due_time": "2026-12-05T09:00:00Z", "created_at": "2026-12-04T00:00:00Z", "updated_at": "2026-12-04T00:00:00Z"}]},
                headers=mob_hdr,
            )
            assert r_rem.status_code == 200

            # Live WSS WebSocket connect + ping + cross-transport idempotent replay
            async with websockets.connect(ws_url, ssl=ssl_ctx, additional_headers=mob_hdr) as ws:
                hello_frame = json.loads(await ws.recv())
                assert hello_frame["type"] == "connected"
                await ws.send(json.dumps({"type": "ping", "ts": 1001}))
                pong = json.loads(await ws.recv())
                assert pong["type"] == "pong"

                # Send SAME request_id="tls_req_1" + SAME message over WSS -> cross-transport replay
                await ws.send(json.dumps({
                    "type": "chat_text",
                    "message": "hello",
                    "session_id": "tls_mob_s1",
                    "request_id": "tls_req_1",
                }))
                replay = json.loads(await ws.recv())
                assert replay["type"] == "chat_stream_end"
                assert replay["idempotent_replay"] is True

            # Revoke device -> immediate HTTP 401 & WSS close
            r_rev = await c.post(f"{base_url}/api/devices/tls_phone_1/revoke", json={"reason": "tls_test_done"}, headers=desk_hdr)
            assert r_rev.status_code == 200
            r_after = await c.get(f"{base_url}/history", headers=mob_hdr)
            assert r_after.status_code == 401
            with pytest.raises(Exception):
                async with websockets.connect(ws_url, ssl=ssl_ctx, additional_headers=mob_hdr):
                    pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log_f.close()

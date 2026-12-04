import sys
"""
app/ws/conversation.py - WebSocket Live Conversation Panel and Voice Turn Handler.
"""

import os
import re
import time
import json
import uuid
import base64
import hmac
import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

try:
    import app.config as config
except ImportError:
    config = None

from app.core.network_security import _is_loopback_connection, _is_origin_allowed, extract_proxy_context
from app.ws.manager import manager
from app.ai.responses import say

try:
    from app.memory import save_message, log_event
except ImportError:
    from memory import save_message, log_event

try:
    from app.pipeline import run_turn, ChatRequest, VoiceTurnState
except ImportError:
    pass

logger = logging.getLogger("jarvis-ws")
_FAST_AFFIRMATIVES = {"done.", "understood.", "all set.", "opened.", "closed.", "cancelled.", "stopped.", "noted.", "ready.", "online.", "right away."}
router = APIRouter(tags=["conversation"])

@router.websocket("/ws/conversation")
async def websocket_conversation(websocket: WebSocket):
    current_enable_lan = getattr(config, "ENABLE_LAN", False)
    current_api_key = getattr(config, "API_KEY", "")
    allowed = getattr(config, "ALLOWED_ORIGINS", [])

    # Reject credentials in URL query parameters immediately (prevents URL logging leaks)
    query_keys = set(websocket.query_params.keys())
    if any(k in query_keys for k in ("token", "api_key", "key", "secret")):
        await websocket.close(code=4400, reason="Credentials in URL query parameters are forbidden.")
        return

    client_host = getattr(websocket.client, "host", "") if websocket.client else ""
    proxy_ctx = extract_proxy_context(client_host, websocket.headers)
    is_loopback = proxy_ctx["is_direct_loopback"]
    always_require = os.getenv("JARVIS_REQUIRE_AUTH_ALWAYS", "false").lower() in ("true", "1", "yes")
    requires_auth = always_require or (not is_loopback)

    from app.core import device_trust
    from app.core.network_security import verify_token_constant_time

    hdr_dev_raw = (
        websocket.headers.get("x-jarvis-device-id")
        or websocket.headers.get("x-device-id")
        or websocket.headers.get("x-client-id")
        or ""
    ).strip()
    sanitized_hdr_id = device_trust.sanitize_device_id(hdr_dev_raw) if hdr_dev_raw else None
    if sanitized_hdr_id and device_trust.is_device_revoked(sanitized_hdr_id):
        await websocket.close(code=4403, reason="Forbidden: device credential revoked")
        return

    # Validate Origin for CORS compliance if an origin header is provided
    origin = websocket.headers.get("origin")
    host_header = websocket.headers.get("host")
    if origin and not _is_origin_allowed(origin, host_header):
        await websocket.close(code=4403, reason="Forbidden: Origin not allowed")
        return

    # Check for Bearer token in WebSocket handshake Authorization header (for native/Android clients)
    auth_header = websocket.headers.get("authorization", "").strip()
    handshake_authenticated = False
    verified_device = None
    if auth_header.startswith("Bearer "):
        bearer_token = auth_header[7:].strip()
        if verify_token_constant_time(bearer_token, current_api_key):
            handshake_authenticated = True
        else:
            verified_device = device_trust.verify_device_token(
                bearer_token,
                device_id=sanitized_hdr_id if hdr_dev_raw else None,
            )
            if verified_device is not None:
                handshake_authenticated = True
            else:
                await websocket.close(code=4401, reason="Unauthorized: invalid handshake bearer token")
                return
    elif auth_header:
        # Malformed Authorization header
        await websocket.close(code=4401, reason="Unauthorized: malformed authorization header")
        return

    await websocket.accept()

    # For non-loopback clients, companion-identified clients, or when strictly configured, require authentication
    # before adding the connection to the active manager or exposing any private data.
    if (requires_auth or sanitized_hdr_id is not None) and not handshake_authenticated:
        try:
            auth_frame = await asyncio.wait_for(websocket.receive_json(), timeout=5.0)
            if not isinstance(auth_frame, dict) or auth_frame.get("type") != "auth" or not auth_frame.get("token"):
                await websocket.send_json({"type": "auth_error", "code": "AUTH_REQUIRED", "message": "Authentication required."})
                await websocket.close(code=4401, reason="Unauthorized: missing or invalid authentication token")
                return
            token = auth_frame.get("token", "")
            frame_dev_id = device_trust.sanitize_device_id(auth_frame.get("device_id")) or sanitized_hdr_id
            if frame_dev_id and device_trust.is_device_revoked(frame_dev_id):
                await websocket.send_json({"type": "auth_error", "code": "DEVICE_REVOKED", "message": "Device revoked."})
                await websocket.close(code=4403, reason="Forbidden: device revoked")
                return
            if verify_token_constant_time(token, current_api_key):
                pass
            else:
                verified_device = device_trust.verify_device_token(token, device_id=frame_dev_id)
                if verified_device is None:
                    await websocket.send_json({"type": "auth_error", "code": "INVALID_TOKEN", "message": "Authentication failed."})
                    await websocket.close(code=4401, reason="Unauthorized: invalid token")
                    return
            await websocket.send_json({"type": "auth_success", "message": "Authentication successful."})
        except (asyncio.TimeoutError, Exception):
            try:
                await websocket.close(code=4401, reason="Unauthorized: authentication timed out")
            except Exception:
                pass
            return

    if verified_device is not None:
        principal_id = verified_device.principal_id
    elif sanitized_hdr_id:
        principal_id = f"device:companion:{sanitized_hdr_id}"
    elif is_loopback:
        principal_id = "desktop:loopback"
    else:
        principal_id = "device:companion"

    requested_hdr_session = (websocket.headers.get("x-session-id") or "").strip()
    session_id = requested_hdr_session if requested_hdr_session else str(uuid.uuid4())
    if requested_hdr_session and not manager.is_session_authorized(session_id, principal_id):
        await websocket.send_json({
            "type": "error",
            "code": "UNAUTHORIZED_SESSION",
            "message": f"Unauthorized access to session '{session_id}'.",
        })
        await websocket.close(code=4403, reason="Forbidden: unauthorized session")
        return

    if session_id and principal_id:
        device_trust.register_session_owner(session_id, principal_id)
    await manager.connect(websocket, session_id=session_id, principal_id=principal_id)
    loop = asyncio.get_running_loop()
    active_turn: Optional[VoiceTurnState] = None

    def cancel_active_turn(detail: Optional[str] = None):
        nonlocal active_turn
        if active_turn is not None:
            u_id = active_turn.utterance_id
            active_turn.cancel()
            from app.voice.local_voice_service import LocalVoiceService
            LocalVoiceService.get_instance().cancel_current_turn()
            if detail:
                logger.info(f"[WS-VOICE] Active turn {u_id} cancelled: {detail}")
            active_turn = None

    async def _handle_text_turn(data: dict, turn: VoiceTurnState, target_session: str):
        content = data.get("content", "")
        sess = data.get("session_id", target_session)
        req_id = data.get("request_id") or data.get("idempotency_key")
        if content.strip():
            ws_dev_id = device_trust.extract_device_id_from_principal(principal_id)
            if not manager.is_session_authorized(sess, principal_id):
                await manager.send_personal(websocket, {
                    "type": "error",
                    "code": "UNAUTHORIZED_SESSION",
                    "message": f"Unauthorized access to session '{sess}'.",
                })
                return
            text_scope = None
            if req_id:
                text_scope = device_trust.build_idempotency_scope_key(
                    "chat:turn", device_id=ws_dev_id, session_id=sess
                )
                text_hash = device_trust.compute_idempotency_payload_hash(
                    "chat:turn", {"message": content}, session_id=sess
                )
                idem_state, cached = device_trust.begin_idempotent_request(
                    principal_id,
                    text_scope,
                    str(req_id),
                    payload_hash=text_hash,
                    device_id=ws_dev_id,
                    session_id=sess,
                    logical_operation="chat:turn",
                    is_mutating=True,
                )
                if idem_state == "completed" and cached is not None:
                    await manager.send_personal(websocket, {
                        "type": "message",
                        "role": "assistant",
                        "content": cached.get("response", ""),
                        "session_id": cached.get("session_id", sess),
                        "request_id": req_id,
                        "idempotent_replay": True,
                        "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                    })
                    return
                if idem_state in ("in_flight", "payload_conflict", "indeterminate", "cancelled"):
                    code_map = {
                        "in_flight": "DUPLICATE_IN_FLIGHT",
                        "payload_conflict": "IDEMPOTENCY_CONFLICT",
                        "indeterminate": "IDEMPOTENCY_INDETERMINATE",
                        "cancelled": "IDEMPOTENCY_CANCELLED",
                    }
                    await manager.send_personal(websocket, {
                        "type": "error",
                        "code": code_map.get(idem_state, "IDEMPOTENCY_CONFLICT"),
                        "message": f"Request '{req_id}' rejected ({idem_state}).",
                        "request_id": req_id,
                    })
                    return
            device_trust.register_session_owner(sess, principal_id)
            try:
                chat_req = ChatRequest(
                    message=content,
                    session_id=sess,
                    principal_id=principal_id,
                    request_id=req_id,
                    skip_user_save=False,
                )
                res = await run_turn(chat_req, source="text")
                if req_id and text_scope:
                    device_trust.complete_idempotent_request(
                        principal_id,
                        text_scope,
                        str(req_id),
                        {"response": res.response, "session_id": res.session_id, "trace_id": res.trace_id},
                    )
            except asyncio.CancelledError:
                if req_id and text_scope:
                    device_trust.abort_idempotent_request(
                        principal_id, text_scope, str(req_id), outcome="cancelled", pre_execution=False, detail="ws_text_cancelled"
                    )
                logger.info("[WS-TEXT] Text turn task was cancelled.")
            except Exception as e:
                if req_id and text_scope:
                    device_trust.abort_idempotent_request(
                        principal_id, text_scope, str(req_id), outcome="indeterminate", pre_execution=False, detail=str(e)[:120]
                    )
                reply = say("err_circuits_busy")
                log_event("error", f"Ollama WS error: {str(e)}")
                save_message(sess, "assistant", reply)
                await manager.broadcast({
                    "type": "message",
                    "role": "assistant",
                    "content": reply,
                    "session_id": sess,
                    "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                })

    async def _handle_streamed_chat_turn(data: dict, turn: VoiceTurnState, default_session: str):
        message = data.get("message") or data.get("content") or ""
        sess = data.get("session_id") or default_session
        uid = data.get("user_id") or "default_user"
        req_id = data.get("request_id") or data.get("idempotency_key")
        trace_id = str(uuid.uuid4())

        if not message.strip():
            return

        ws_dev_id = device_trust.extract_device_id_from_principal(principal_id)
        if not manager.is_session_authorized(sess, principal_id):
            await manager.send_personal(websocket, {
                "type": "error",
                "code": "UNAUTHORIZED_SESSION",
                "message": f"Unauthorized access to session '{sess}'.",
            })
            return

        stream_scope = None
        if req_id:
            stream_scope = device_trust.build_idempotency_scope_key(
                "chat:turn", device_id=ws_dev_id, session_id=sess
            )
            stream_hash = device_trust.compute_idempotency_payload_hash(
                "chat:turn", {"message": message}, session_id=sess
            )
            idem_state, cached = device_trust.begin_idempotent_request(
                principal_id,
                stream_scope,
                str(req_id),
                payload_hash=stream_hash,
                device_id=ws_dev_id,
                session_id=sess,
                logical_operation="chat:turn",
                is_mutating=True,
            )
            if idem_state == "completed" and cached is not None:
                await manager.send_personal(websocket, {
                    "type": "chat_stream_end",
                    "response": cached.get("response", ""),
                    "session_id": cached.get("session_id", sess),
                    "trace_id": cached.get("trace_id", trace_id),
                    "request_id": req_id,
                    "idempotent_replay": True,
                })
                return
            if idem_state in ("in_flight", "payload_conflict", "indeterminate", "cancelled"):
                code_map = {
                    "in_flight": "DUPLICATE_IN_FLIGHT",
                    "payload_conflict": "IDEMPOTENCY_CONFLICT",
                    "indeterminate": "IDEMPOTENCY_INDETERMINATE",
                    "cancelled": "IDEMPOTENCY_CANCELLED",
                }
                await manager.send_personal(websocket, {
                    "type": "error",
                    "code": code_map.get(idem_state, "IDEMPOTENCY_CONFLICT"),
                    "message": f"Request '{req_id}' rejected ({idem_state}).",
                    "request_id": req_id,
                })
                return

        first_token_sent = False
        t_start = time.perf_counter()
        time_to_first_token_ms = 0.0
        partial_tokens = []

        async def ws_token_sink(token: str):
            nonlocal first_token_sent, time_to_first_token_ms
            if turn.cancel_event.is_set():
                return
            if not first_token_sent:
                time_to_first_token_ms = round((time.perf_counter() - t_start) * 1000, 2)
                await manager.send_personal(websocket, {
                    "type": "chat_stream_start",
                    "session_id": sess,
                    "trace_id": trace_id,
                })
                first_token_sent = True
            partial_tokens.append(token)
            await manager.send_personal(websocket, {
                "type": "chat_token",
                "token": token,
                "session_id": sess,
                "trace_id": trace_id,
            })

        device_trust.register_session_owner(sess, principal_id)
        chat_req = ChatRequest(
            message=message,
            session_id=sess,
            user_id=uid,
            principal_id=principal_id,
            skip_user_save=False,
        )

        turn_timeout = float(os.getenv("JARVIS_TURN_TIMEOUT_SECONDS", "90.0"))
        try:
            turn_res = await asyncio.wait_for(
                run_turn(
                    chat_req,
                    source="text",
                    token_sink=ws_token_sink,
                    turn_state=turn,
                ),
                timeout=turn_timeout,
            )

            if turn.cancel_event.is_set():
                if req_id and stream_scope:
                    device_trust.abort_idempotent_request(
                        principal_id, stream_scope, str(req_id), outcome="cancelled", pre_execution=False, detail="ws_stream_cancelled"
                    )
                partial = "".join(partial_tokens).strip()
                await manager.send_personal(websocket, {
                    "type": "chat_stream_cancelled",
                    "partial_response": partial,
                    "session_id": sess,
                })
                return

            full_response = turn_res.response
            if not first_token_sent:
                time_to_first_token_ms = round((time.perf_counter() - t_start) * 1000, 2)
                await manager.send_personal(websocket, {
                    "type": "chat_stream_start",
                    "session_id": sess,
                    "trace_id": trace_id,
                })
                if full_response:
                    await manager.send_personal(websocket, {
                        "type": "chat_token",
                        "token": full_response,
                        "session_id": sess,
                        "trace_id": trace_id,
                    })

            timings = dict(turn_res.timings or {})
            timings["time_to_first_token_ms"] = time_to_first_token_ms

            await manager.send_personal(websocket, {
                "type": "chat_stream_end",
                "response": full_response,
                "session_id": sess,
                "trace_id": trace_id,
                "timings": timings,
            })
            if req_id and stream_scope:
                device_trust.complete_idempotent_request(
                    principal_id,
                    stream_scope,
                    str(req_id),
                    {"response": full_response, "session_id": sess, "trace_id": trace_id},
                )

        except asyncio.TimeoutError:
            if req_id and stream_scope:
                device_trust.abort_idempotent_request(
                    principal_id, stream_scope, str(req_id), outcome="indeterminate", pre_execution=False, detail="ws_timeout"
                )
            logger.error(f"[WS-CHAT-STREAM] Turn timed out after {turn_timeout}s.")
            err_reply = "The request timed out after 90 seconds. Please try again."
            is_partial = bool(partial_tokens)
            meta = {
                "error": "CHAT_TIMEOUT",
                "interrupted": is_partial,
                "partial_response": "".join(partial_tokens).strip() if is_partial else None,
            }
            save_message(sess, "assistant", err_reply, metadata=meta)
            await manager.send_personal(websocket, {
                "type": "chat_error",
                "code": "CHAT_TIMEOUT",
                "message": err_reply,
                "session_id": sess,
            })
            await manager.send_personal(websocket, {
                "type": "chat_stream_end",
                "response": err_reply,
                "session_id": sess,
                "trace_id": trace_id,
                "timings": {"error": "CHAT_TIMEOUT", "interrupted": is_partial, "total_turnaround_ms": round((time.perf_counter() - t_start) * 1000, 2)},
            })
        except asyncio.CancelledError:
            if req_id and stream_scope:
                device_trust.abort_idempotent_request(
                    principal_id, stream_scope, str(req_id), outcome="cancelled", pre_execution=False, detail="ws_cancelled"
                )
            partial = "".join(partial_tokens).strip()
            await manager.send_personal(websocket, {
                "type": "chat_stream_cancelled",
                "partial_response": partial,
                "session_id": sess,
            })
        except Exception as e:
            if req_id and stream_scope:
                device_trust.abort_idempotent_request(
                    principal_id, stream_scope, str(req_id), outcome="indeterminate", pre_execution=False, detail=str(e)[:120]
                )
            logger.error(f"[WS-CHAT-STREAM] Error: {e}")
            reply = say("err_generic", error=str(e)[:100])
            is_partial = bool(partial_tokens)
            meta = {
                "error": str(e)[:150],
                "interrupted": is_partial,
                "partial_response": "".join(partial_tokens).strip() if is_partial else None,
            }
            save_message(sess, "assistant", reply, metadata=meta)
            await manager.send_personal(websocket, {
                "type": "chat_error",
                "code": "SERVER_ERROR",
                "message": str(e)[:150],
                "session_id": sess,
            })
            await manager.send_personal(websocket, {
                "type": "chat_stream_end",
                "response": reply,
                "session_id": sess,
                "trace_id": trace_id,
                "timings": {"error": "SERVER_ERROR", "interrupted": is_partial, "total_turnaround_ms": round((time.perf_counter() - t_start) * 1000, 2)},
            })

    async def _handle_voice_turn(
        turn_data: dict,
        turn: VoiceTurnState,
        default_session: str,
        pre_transcribed=None,
        audio_bytes: Optional[bytes] = None,
    ):
        from app.voice.local_voice_service import LocalVoiceService, is_stop_phrase
        from app.voice.voice_vocabulary import (
            is_low_confidence_utterance,
            is_whisper_hallucination,
            looks_incomplete,
            merge_continuation,
            is_affirmative,
            is_negative,
            get_confirmation_gate,
            get_continuation_buffer,
        )
        from app.voice.voice_diagnostics import VoiceDiagnosticEvent, get_voice_diagnostic_logger

        t_voice_start = time.perf_counter()
        v_svc = LocalVoiceService.get_instance()
        u_id = turn.utterance_id
        raw_b64 = turn_data.get("audio", "")
        format_hint = turn_data.get("format", "webm")
        target_session = turn_data.get("session_id", default_session)
        target_user = turn_data.get("user_id") or "default_user"
        first_token_time: Optional[float] = None
        first_audio_time: Optional[float] = None

        if not manager.bind_session(websocket, target_session, principal_id=principal_id):
            await manager.send_personal(websocket, {
                "type": "error",
                "code": "UNAUTHORIZED_SESSION",
                "message": f"Unauthorized voice access to session '{target_session}'.",
            })
            return

        try:
            if audio_bytes is None:
                if not raw_b64:
                    return
                audio_bytes = base64.b64decode(raw_b64)

            from app.voice.voice_debug import create_voice_debug_session
            dbg_session = await create_voice_debug_session(
                turn_id=str(u_id),
                session_id=target_session,
                audio_bytes=audio_bytes,
                format_hint=format_hint,
            )

            if turn.cancel_event.is_set():
                return

            # Broadcast thinking state immediately
            await manager.broadcast({
                "type": "voice_state",
                "state": "thinking",
                "utterance_id": u_id,
            })

            # Transcribe with Groq STT (whisper-large-v3-turbo) / faster-whisper
            if pre_transcribed is not None:
                recognized_text = pre_transcribed
            else:
                try:
                    recognized_text = await v_svc.transcribe(audio_bytes, format_hint=format_hint)
                except Exception as stt_err:
                    err_detail = str(stt_err)
                    logger.error(f"[WS-VOICE] STT error: {err_detail}")
                    if dbg_session:
                        dbg_session.set_error(f"STT error: {err_detail}")
                        await dbg_session.save()
                    diag_event = VoiceDiagnosticEvent(
                        turn_id=str(u_id),
                        timestamp=datetime.now(timezone.utc).isoformat(),
                        audio_duration_s=round(len(audio_bytes) / 32000.0, 2),
                        endpoint_wait_ms=0.0,
                        upload_ms=0.0,
                        stt_provider="faster-whisper",
                        stt_model="error",
                        stt_ms=0.0,
                        stt_confidence=0.0,
                        raw_transcript="",
                        normalized_transcript="",
                        intent="ERROR",
                        execution_path="error",
                        total_ms=round((time.perf_counter() - t_voice_start) * 1000, 2),
                        turn_source="browser_hud",
                        audio_format=format_hint,
                        audio_bytes=len(audio_bytes),
                    )
                    get_voice_diagnostic_logger().record(diag_event)
                    err_code = getattr(stt_err, "code", "audio_invalid_container" if "audio_invalid_container" in err_detail else "speech_recognition_failed")
                    await manager.broadcast({
                        "type": "voice_error",
                        "error": f"Speech recognition failed: {err_detail}",
                        "detail": err_detail,
                        "code": err_code,
                        "utterance_id": u_id,
                        "session_id": target_session,
                    }, session_id=target_session)
                    await manager.broadcast({
                        "type": "voice_state",
                        "state": "idle",
                        "detail": f"STT failed: {err_detail}",
                        "utterance_id": u_id,
                    })
                    return

            if turn.cancel_event.is_set():
                return

            raw_transcript = getattr(recognized_text, "raw_text", str(recognized_text))
            stt_confidence = getattr(recognized_text, "confidence", None)
            stt_latency = getattr(recognized_text, "latency_ms", 0.0)
            audio_dur = getattr(recognized_text, "duration_s", round(len(audio_bytes) / 32000.0, 2))
            groq_opted_in = (
                bool(os.getenv("GROQ_API_KEY", "").strip())
                and os.getenv("GROQ_STT_ENABLED", "false").lower() in ("true", "1", "yes")
                and os.getenv("JARVIS_CLOUD_USE_ENABLED", "false").lower() in ("true", "1", "yes")
            )
            stt_prov = getattr(recognized_text, "provider", "groq" if groq_opted_in else "faster-whisper")
            stt_mod = getattr(recognized_text, "model", "default")
            seg_count = getattr(recognized_text, "segments_count", 1)

            if dbg_session:
                dbg_session.update_stt(
                    raw_text=raw_transcript,
                    processed_text=str(recognized_text),
                    confidence=stt_confidence,
                    duration_s=audio_dur,
                    stt_ms=stt_latency,
                    provider=stt_prov,
                    model=stt_mod,
                )

            if not str(recognized_text).strip():
                if dbg_session:
                    dbg_session.set_error("no_speech_detected")
                    await dbg_session.save()
                diag_event = VoiceDiagnosticEvent(
                    turn_id=str(u_id),
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    audio_duration_s=audio_dur,
                    endpoint_wait_ms=0.0,
                    upload_ms=0.0,
                    stt_provider=stt_prov,
                    stt_model=stt_mod,
                    stt_ms=stt_latency,
                    stt_confidence=0.0,
                    raw_transcript="",
                    normalized_transcript="",
                    intent="NO_SPEECH",
                    execution_path="no_speech",
                    total_ms=round((time.perf_counter() - t_voice_start) * 1000, 2),
                    turn_source="browser_hud",
                    audio_format=format_hint,
                    audio_bytes=len(audio_bytes),
                    segments_count=seg_count,
                )
                get_voice_diagnostic_logger().record(diag_event)
                await manager.broadcast({
                    "type": "voice_transcript",
                    "text": "(no speech detected)",
                    "final": True,
                    "utterance_id": u_id,
                    "session_id": target_session,
                }, session_id=target_session)
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "listening",
                    "detail": "no speech detected - speak clearly into microphone",
                    "utterance_id": u_id,
                })
                return

            # Whisper silence hallucination rejection
            no_speech_p = getattr(recognized_text, "no_speech_prob", None)
            if is_whisper_hallucination(str(recognized_text), no_speech_prob=no_speech_p):
                logger.info(f"[WS-VOICE] Discarded Whisper silence hallucination: '{recognized_text}'")
                if dbg_session:
                    dbg_session.update_filter("is_whisper_hallucination", True)
                    dbg_session.set_error("silence_hallucination_discarded")
                    await dbg_session.save()
                diag_event = VoiceDiagnosticEvent(
                    turn_id=str(u_id),
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    audio_duration_s=audio_dur,
                    endpoint_wait_ms=0.0,
                    upload_ms=0.0,
                    stt_provider=stt_prov,
                    stt_model=stt_mod,
                    stt_ms=stt_latency,
                    stt_confidence=stt_confidence,
                    raw_transcript=raw_transcript,
                    normalized_transcript=str(recognized_text),
                    intent="SILENCE_HALLUCINATION",
                    execution_path="discarded",
                    total_ms=round((time.perf_counter() - t_voice_start) * 1000, 2),
                    turn_source="browser_hud",
                    audio_format=format_hint,
                    audio_bytes=len(audio_bytes),
                    segments_count=seg_count,
                )
                get_voice_diagnostic_logger().record(diag_event)
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "idle",
                    "detail": "silence artifact discarded",
                    "utterance_id": u_id,
                })
                return

            # Low-confidence clarification check (Phase 2 Requirement 8)
            if is_low_confidence_utterance(recognized_text, stt_confidence):
                if dbg_session:
                    dbg_session.update_filter("is_low_confidence_utterance", True)
                    await dbg_session.save()
                clarification = say("clarify_repeat")
                await manager.broadcast({
                    "type": "voice_transcript",
                    "text": "(unclear audio)",
                    "final": True,
                    "utterance_id": u_id,
                    "session_id": target_session,
                }, session_id=target_session)
                synth_chunks = await v_svc.synthesize(clarification, utterance_id=u_id)
                total_chunks = len(synth_chunks)
                for idx, (sentence, wav_bytes) in enumerate(synth_chunks):
                    if turn.cancel_event.is_set() or turn.discard_chunks:
                        break
                    b64_wav = v_svc.wav_to_base64(wav_bytes)
                    await manager.send_personal(websocket, {
                        "type": "voice_audio_chunk",
                        "audio": b64_wav,
                        "text": sentence,
                        "index": idx,
                        "total": total_chunks,
                        "is_final": (idx == total_chunks - 1),
                        "utterance_id": u_id,
                    })
                return

            # Continuation buffer logic
            cont_buf = get_continuation_buffer()
            gate = get_confirmation_gate()

            is_truncated = bool(turn_data.get("truncated", False))
            prev_cont = cont_buf.pop(target_session)
            if prev_cont:
                clean_voice_text = merge_continuation(prev_cont.text, str(recognized_text))
                clips_count = prev_cont.clips_count + 1
            else:
                clean_voice_text = str(recognized_text).strip()
                clips_count = 1

            is_inc = looks_incomplete(clean_voice_text, truncated=is_truncated)
            if is_inc and clips_count < 3:
                logger.info(f"[WS-VOICE] Utterance looks incomplete (clip {clips_count}): '{clean_voice_text}'. Holding in continuation buffer.")
                await manager.broadcast({
                    "type": "voice_transcript",
                    "text": clean_voice_text,
                    "final": False,
                    "utterance_id": u_id,
                    "session_id": target_session,
                }, session_id=target_session)
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "listening",
                    "detail": "waiting for continuation",
                    "utterance_id": u_id,
                })

                async def _continuation_timeout():
                    try:
                        await asyncio.sleep(4.0)
                        held = cont_buf.pop(target_session)
                        if held and not turn.cancel_event.is_set():
                            logger.info(f"[WS-VOICE] Continuation window expired for {target_session}. Finalizing turn: '{held.text}'")
                            await _handle_voice_turn(
                                {"audio": "", "session_id": target_session, "truncated": False},
                                turn,
                                default_session,
                                pre_transcribed=held.text,
                                audio_bytes=b"",
                            )
                    except asyncio.CancelledError:
                        pass

                timer_task = asyncio.create_task(_continuation_timeout())
                cont_buf.store(target_session, clean_voice_text, timer_task=timer_task, clips_count=clips_count)
                return

            # Complete turn: emit final voice_transcript
            await manager.broadcast({
                "type": "voice_transcript",
                "text": clean_voice_text,
                "final": True,
                "provider": stt_prov,
                "cloud_call": (stt_prov == "groq"),
                "utterance_id": u_id,
                "session_id": target_session,
            }, session_id=target_session)

            # Check for instant interruption / stop phrase
            if is_stop_phrase(clean_voice_text):
                v_svc.cancel_current_turn()
                turn.cancel()
                gate.clear(target_session)
                cont_buf.clear(target_session)
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "idle",
                    "detail": "stopped by user",
                })
                return

            # Execution Confirmation Gate Check
            is_confirmed_execution = False
            pending_gate = gate.pop(target_session)
            if pending_gate:
                if is_affirmative(clean_voice_text):
                    logger.info(f"[WS-VOICE] Confirmed execution of gated action: '{pending_gate.original_text}'")
                    clean_voice_text = pending_gate.original_text
                    is_confirmed_execution = True
                elif is_negative(clean_voice_text):
                    logger.info(f"[WS-VOICE] Cancelled gated action: '{pending_gate.original_text}'")
                    reply = say("action_cancelled")
                    synth_chunks = await v_svc.synthesize(reply, utterance_id=u_id)
                    total_chunks = len(synth_chunks)
                    for idx, (sentence, wav_bytes) in enumerate(synth_chunks):
                        if turn.cancel_event.is_set() or turn.discard_chunks:
                            break
                        if first_audio_time is None:
                            first_audio_time = time.perf_counter()
                        b64_wav = v_svc.wav_to_base64(wav_bytes)
                        await manager.send_personal(websocket, {
                            "type": "voice_audio_chunk",
                            "audio": b64_wav,
                            "text": sentence,
                            "index": idx,
                            "total": total_chunks,
                            "is_final": (idx == total_chunks - 1),
                            "utterance_id": u_id,
                        })
                    return


            # Mark confirmation if confirmed by affirmative response
            turn.is_confirmed = is_confirmed_execution
            turn.stt_confidence = stt_confidence

            turn.is_speaking = True
            await manager.broadcast({
                "type": "voice_state",
                "state": "speaking",
                "utterance_id": u_id,
            })

            sentence_buf = ""
            sentence_idx = 0
            all_sentences = []
            delim_pat = re.compile(r'(?<=[.?!])\s+|\n+')
            tokens_streamed = False

            async def voice_token_sink(token: str):
                nonlocal sentence_buf, sentence_idx, tokens_streamed, first_token_time, first_audio_time
                tokens_streamed = True
                if first_token_time is None:
                    first_token_time = time.perf_counter()
                if turn.cancel_event.is_set() or turn.discard_chunks:
                    return
                sentence_buf += token
                parts = delim_pat.split(sentence_buf)
                if len(parts) > 1:
                    completed = parts[0].strip()
                    sentence_buf = sentence_buf[len(parts[0]):].lstrip()
                    cleaned_completed = v_svc.clean_text_for_speech(completed)
                    is_concise_ack = bool(re.match(r'^(?:done|understood|all set|opened|closed|cancelled|stopped|noted|ready|online|right away|yes|no)[.!]?$', cleaned_completed, re.IGNORECASE))
                    is_standard_sentence = (len(cleaned_completed.split()) >= 3 or len(cleaned_completed) > 12)

                    if (is_concise_ack or is_standard_sentence) and cleaned_completed not in all_sentences:
                        all_sentences.append(cleaned_completed)
                        synth_res = await v_svc.synthesize_sentence(cleaned_completed, utterance_id=u_id)
                        if synth_res and not (turn.cancel_event.is_set() or turn.discard_chunks or u_id != v_svc.get_active_utterance_id()):
                            if first_audio_time is None:
                                first_audio_time = time.perf_counter()
                            sent_text, wav_bytes = synth_res
                            b64_wav = v_svc.wav_to_base64(wav_bytes)
                            await manager.send_personal(websocket, {
                                "type": "voice_audio_chunk",
                                "audio": b64_wav,
                                "text": sent_text,
                                "index": sentence_idx,
                                "total": -1,
                                "is_final": False,
                                "utterance_id": u_id,
                                "interrupted": False,
                            })
                            sentence_idx += 1

            chat_req = ChatRequest(
                message=clean_voice_text,
                session_id=target_session,
                user_id=target_user,
                skip_user_save=False,
            )

            turn_timeout = float(os.getenv("JARVIS_TURN_TIMEOUT_SECONDS", "90.0"))
            try:
                turn_res = await asyncio.wait_for(
                    run_turn(
                        chat_req,
                        source="voice",
                        token_sink=voice_token_sink,
                        turn_state=turn,
                    ),
                    timeout=turn_timeout,
                )
            except asyncio.TimeoutError:
                logger.error(f"[WS-VOICE] Turn timed out after {turn_timeout}s.")
                await manager.send_personal(websocket, {
                    "type": "chat_error",
                    "code": "VOICE_TIMEOUT",
                    "message": "Voice request timed out after 90 seconds.",
                    "session_id": target_session,
                })
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "idle",
                    "detail": "turn timeout",
                })
                return

            if turn.cancel_event.is_set() or turn.discard_chunks:
                return

            if tokens_streamed:
                rem_text = sentence_buf.strip()
                if rem_text and not (turn.cancel_event.is_set() or turn.discard_chunks or u_id != v_svc.get_active_utterance_id()):
                    cleaned_rem = v_svc.clean_text_for_speech(rem_text)
                    if cleaned_rem and cleaned_rem not in all_sentences:
                        all_sentences.append(cleaned_rem)
                        synth_res = await v_svc.synthesize_sentence(cleaned_rem, utterance_id=u_id)
                        if synth_res and not (turn.cancel_event.is_set() or turn.discard_chunks or u_id != v_svc.get_active_utterance_id()):
                            if first_audio_time is None:
                                first_audio_time = time.perf_counter()
                            sent_text, wav_bytes = synth_res
                            b64_wav = v_svc.wav_to_base64(wav_bytes)
                            await manager.send_personal(websocket, {
                                "type": "voice_audio_chunk",
                                "audio": b64_wav,
                                "text": sent_text,
                                "index": sentence_idx,
                                "total": sentence_idx + 1,
                                "is_final": True,
                                "utterance_id": u_id,
                                "interrupted": False,
                            })
                            sentence_idx += 1
                elif sentence_idx > 0 and not turn.cancel_event.is_set():
                    await manager.send_personal(websocket, {
                        "type": "voice_audio_chunk",
                        "audio": "",
                        "text": "",
                        "index": sentence_idx,
                        "total": sentence_idx,
                        "is_final": True,
                        "utterance_id": u_id,
                        "interrupted": False,
                    })
            else:
                if turn_res.response and not (turn.cancel_event.is_set() or turn.discard_chunks):
                    spoken_text = v_svc.format_voice_summary(turn_res.response, user_query=clean_voice_text)
                    try:
                        synth_chunks = await v_svc.synthesize(spoken_text, utterance_id=u_id)
                    except Exception as tts_err:
                        logger.error(f"[WS-VOICE] TTS error: {tts_err}", exc_info=True)
                        synth_chunks = []

                    total_chunks = len(synth_chunks)
                    for idx, (sentence, wav_bytes) in enumerate(synth_chunks):
                        if turn.cancel_event.is_set() or turn.discard_chunks:
                            break
                        b64_wav = v_svc.wav_to_base64(wav_bytes)
                        await manager.send_personal(websocket, {
                            "type": "voice_audio_chunk",
                            "audio": b64_wav,
                            "text": sentence,
                            "index": idx,
                            "total": total_chunks,
                            "is_final": (idx == total_chunks - 1),
                            "utterance_id": u_id,
                        })

            chat_res = turn_res
            # Final state update and comprehensive diagnostic telemetry logging
            endpoint_wait_ms = float(turn_data.get("endpoint_wait_ms", 0.0))
            upload_ms = float(turn_data.get("upload_ms", 0.0))
            total_latency_ms = round((time.perf_counter() - t_voice_start) * 1000, 2)
            detected_intent = getattr(chat_res.intent, "value", str(chat_res.intent)) if hasattr(chat_res, "intent") else str(getattr(chat_res, "timings", {}).get("intent", "GENERAL_CHAT"))
            exec_path_str = getattr(chat_res.execution_path, "value", str(chat_res.execution_path)) if hasattr(chat_res, "execution_path") else str(getattr(chat_res, "timings", {}).get("execution_path", "standard"))

            ttft_ms = round((first_token_time - t_voice_start) * 1000, 2) if first_token_time else None
            first_audio_ms = round((first_audio_time - t_voice_start) * 1000, 2) if first_audio_time else 0.0

            diag_event = VoiceDiagnosticEvent(
                turn_id=str(u_id),
                timestamp=datetime.now(timezone.utc).isoformat(),
                audio_duration_s=audio_dur,
                endpoint_wait_ms=endpoint_wait_ms,
                upload_ms=upload_ms,
                stt_provider=stt_prov,
                stt_model=stt_mod,
                stt_ms=stt_latency,
                stt_confidence=stt_confidence,
                raw_transcript=raw_transcript,
                normalized_transcript=str(recognized_text),
                normalize_ms=getattr(recognized_text, "normalize_ms", 0.0),
                intent=str(detected_intent),
                intent_confidence=float(getattr(chat_res, "timings", {}).get("intent_confidence", 1.0)),
                classify_ms=float(getattr(chat_res, "timings", {}).get("intent_classification_ms", 0.0)),
                execution_path=exec_path_str,
                llm_ttft_ms=ttft_ms,
                tts_engine="piper",
                first_audio_ms=first_audio_ms,
                total_ms=total_latency_ms,
                turn_source=turn_data.get("source", "browser_hud"),
                continued=bool(clips_count > 1),
                gated=bool(is_confirmed_execution or getattr(chat_res, "requires_confirmation", False)),
                normalization_log=getattr(recognized_text, "normalization_log", []),
                cancelled=bool(turn.cancel_event.is_set()),
                audio_sample_rate=16000,
                audio_format=format_hint,
                audio_bytes=len(audio_bytes),
                segments_count=seg_count,
            )
            get_voice_diagnostic_logger().record(diag_event)
            if dbg_session:
                dbg_session.update_intent(str(detected_intent), classify_ms=float(getattr(chat_res, "timings", {}).get("intent_classification_ms", 0.0)))
                dbg_session.update_filter("looks_incomplete", is_inc)
                dbg_session.update_filter("is_potentially_destructive", bool(is_confirmed_execution or getattr(chat_res, "requires_confirmation", False)))
                await dbg_session.save()
            await manager.broadcast({
                "type": "voice_diagnostic",
                "diagnostic": diag_event.to_dict(),
                "utterance_id": u_id,
            })

        except asyncio.CancelledError:
            logger.info(f"[WS-VOICE] Turn {u_id} task was cancelled.")
            turn.cancel()
        except Exception as e:
            logger.error(f"[WS-VOICE] Turn {u_id} error: {e}", exc_info=True)
        finally:
            turn.is_speaking = False
            if turn.cancel_event.is_set():
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "idle",
                    "detail": "turn cancelled",
                    "utterance_id": u_id,
                })
            else:
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "listening",
                    "utterance_id": u_id,
                })

    try:
        await manager.send_personal(websocket, {
            "type":       "connected",
            "event_id":   f"evt_{uuid.uuid4().hex[:12]}",
            "message":    say("ws_connected"),
            "session_id": session_id,
            "principal_id": principal_id,
            "timestamp":  datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        })

        while True:
            raw_text = await websocket.receive_text()
            own_dev_id = device_trust.extract_device_id_from_principal(principal_id)
            if own_dev_id and device_trust.is_device_revoked(own_dev_id):
                await manager.send_personal(websocket, {
                    "type": "auth_error",
                    "code": "DEVICE_REVOKED",
                    "message": "Device credential has been revoked.",
                })
                await websocket.close(code=4403, reason="Device revoked")
                break
            if len(raw_text) > 1024 * 1024:  # 1MB limit
                await manager.send_personal(websocket, {
                    "type": "error",
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": "Message exceeds maximum size limit of 1MB.",
                })
                continue
            try:
                data = json.loads(raw_text)
            except Exception:
                await manager.send_personal(websocket, {
                    "type": "error",
                    "code": "INVALID_JSON",
                    "message": "Malformed JSON payload.",
                })
                continue

            msg_type = data.get("type", "message")
            req_sess = data.get("session_id")
            if req_sess and isinstance(req_sess, str):
                authorized = manager.bind_session(websocket, req_sess, principal_id=principal_id)
                if not authorized:
                    await manager.send_personal(websocket, {
                        "type": "error",
                        "code": "UNAUTHORIZED_SESSION",
                        "message": f"Unauthorized access to session '{req_sess}'.",
                    })
                    continue

            if msg_type == "auth":
                # Handle late/voluntary auth for loopback connections
                token = data.get("token", "")
                _key = getattr(config, "API_KEY", "") if config else ""
                _dev = device_trust.verify_device_token(token, device_id=sanitized_hdr_id)
                if verify_token_constant_time(token, _key) or _dev is not None:
                    await manager.send_personal(websocket, {"type": "auth_success", "message": "Authenticated."})
                else:
                    await manager.send_personal(websocket, {"type": "auth_error", "code": "INVALID_TOKEN", "message": "Authentication failed."})

            elif msg_type == "ping":
                await manager.send_personal(websocket, {
                    "type":      "pong",
                    "event_id":  f"pong_{uuid.uuid4().hex[:12]}",
                    "session_id": session_id,
                    "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                })

            elif msg_type == "status":
                _mmod = sys.modules.get("app.main") or sys.modules.get("main")
                _gs = getattr(_mmod, "get_status", None) if _mmod else None
                status_data = await _gs() if _gs else {}
                await manager.send_personal(websocket, {
                    "type": "status",
                    **status_data,
                })

            elif msg_type == "message":
                cancel_active_turn("superseded by new message")
                turn = VoiceTurnState(utterance_id=0)
                active_turn = turn
                turn.task = asyncio.create_task(_handle_text_turn(data, turn, session_id))

            elif msg_type == "chat_text":
                cancel_active_turn("superseded by new chat_text")
                turn = VoiceTurnState(utterance_id=0)
                active_turn = turn
                turn.task = asyncio.create_task(_handle_streamed_chat_turn(data, turn, session_id))

            elif msg_type == "voice_text":
                from app.voice.local_voice_service import LocalVoiceService
                v_svc = LocalVoiceService.get_instance()
                typed_text = data.get("text") or data.get("message") or ""
                target_session = data.get("session_id", session_id)
                if typed_text.strip():
                    cancel_active_turn("superseded by new voice_text")
                    u_id = v_svc.start_turn()
                    turn = VoiceTurnState(utterance_id=u_id)
                    active_turn = turn
                    turn.task = asyncio.create_task(_handle_voice_turn(
                        data, turn, target_session,
                        pre_transcribed=typed_text,
                        audio_bytes=b"",
                    ))

            elif msg_type == "chat_cancel":
                cancel_sess = data.get("session_id", session_id)
                cancel_active_turn("cancelled by user via chat_cancel")

            elif msg_type == "voice_start":
                from app.voice.local_voice_service import LocalVoiceService
                v_svc = LocalVoiceService.get_instance()
                cancel_active_turn("superseded by voice_start")
                u_id = v_svc.start_turn()
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "listening",
                    "utterance_id": u_id,
                })

            elif msg_type == "voice_audio":
                from app.voice.local_voice_service import LocalVoiceService, is_stop_phrase
                v_svc = LocalVoiceService.get_instance()
                raw_b64 = data.get("audio", "")
                format_hint = data.get("format", "webm")
                target_session = data.get("session_id", session_id)

                try:
                    audio_bytes = base64.b64decode(raw_b64) if raw_b64 else b""
                except Exception as b64_err:
                    logger.error(f"[WS-VOICE] Base64 decode error: {b64_err}")
                    continue

                if not audio_bytes:
                    continue

                # Stop-phrase interruption detection: check if active turn is speaking
                if active_turn and active_turn.is_speaking and not active_turn.cancel_event.is_set():
                    try:
                        interruption_res = await v_svc.transcribe(audio_bytes, format_hint=format_hint)
                    except Exception as e:
                        interruption_res = ""

                    if is_stop_phrase(str(interruption_res)):
                        logger.info(f"[WS-VOICE] Stop phrase '{interruption_res}' detected during speaking turn. Cancelling.")
                        cancel_active_turn("stopped by user via stop phrase")
                        await manager.broadcast({
                            "type": "voice_state",
                            "state": "idle",
                            "detail": "stopped by user",
                        })
                        continue
                    else:
                        # User spoke a new command while speaking: cancel old turn and start new turn with pre-transcribed text
                        cancel_active_turn("interrupted by new user speech")
                        u_id = v_svc.start_turn()
                        turn = VoiceTurnState(utterance_id=u_id)
                        active_turn = turn
                        turn.task = asyncio.create_task(_handle_voice_turn(
                            data, turn, target_session,
                            pre_transcribed=interruption_res,
                            audio_bytes=audio_bytes,
                        ))
                else:
                    cancel_active_turn("superseded by new voice_audio")
                    u_id = v_svc.start_turn()
                    turn = VoiceTurnState(utterance_id=u_id)
                    active_turn = turn
                    turn.task = asyncio.create_task(_handle_voice_turn(
                        data, turn, target_session,
                        audio_bytes=audio_bytes,
                    ))

            elif msg_type == "voice_cancel":
                cancel_active_turn("cancelled by user")
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "idle",
                    "detail": "cancelled by user",
                })

            elif msg_type == "voice_stop":
                cancel_active_turn("stopped by user")
                await manager.broadcast({
                    "type": "voice_state",
                    "state": "idle",
                })

    except WebSocketDisconnect:
        manager.disconnect(websocket)
        print("[JARVIS] WebSocket client disconnected.")
    except Exception as e:
        manager.disconnect(websocket)
        log_event("error", f"WebSocket error: {str(e)}")
    finally:
        cancel_active_turn("connection closed")


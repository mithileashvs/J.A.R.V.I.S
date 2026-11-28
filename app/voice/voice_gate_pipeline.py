"""
app/voice/voice_gate_pipeline.py - Pipeline voice gates for utterance validation and confirmation.

Encapsulates voice gating:
- Low-confidence mumble / noise artifact detection
- Immediate voice stop phrase cancellation
- Dangling / incomplete utterance detection
- Pre-routing & post-routing destructive command voice read-back gates
"""

import os
import time
from datetime import datetime, timezone
from typing import Optional, Any

from app.conversation.intent_router import Intent
from app.conversation.turn_context import TurnResult
from app.conversation.turn_helpers import ExecutionPath
from app.ai.persona import say
from app.memory import save_message
from app.ws.manager import manager

try:
    from app.automation.workflow_engine import workflow_engine, WorkflowStatus, is_active as _workflow_is_active
except ImportError:
    try:
        from workflow_engine import workflow_engine, WorkflowStatus, is_active as _workflow_is_active
    except ImportError:
        workflow_engine = None
        WorkflowStatus = None
        _workflow_is_active = lambda s: False

from app.voice.voice_vocabulary import (
    is_low_confidence_utterance,
    looks_incomplete,
    is_potentially_destructive,
    get_confirmation_gate,
)
from app.voice.local_voice_service import is_stop_phrase


def check_voice_pre_routing(
    effective_message: str,
    session_id: str,
    source: str,
    turn_state: Any,
    t_chat_start: float,
    timings: dict,
    trace_id: str,
) -> Optional[TurnResult]:
    """Pre-routing voice gate: low-confidence, stop phrase, incomplete utterance, destructive read-back."""
    if source != "voice":
        return None

    # 1. Low-confidence mumble / noise artifact check
    stt_conf = getattr(turn_state, "stt_confidence", None) if turn_state else None
    if is_low_confidence_utterance(effective_message, stt_conf):
        reply = say("clarify_repeat", session_id=session_id)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id, "voice_clarify": True})
        return TurnResult(
            response=reply, session_id=session_id, intent=Intent.GENERAL_CHAT,
            execution_path=ExecutionPath.FAST, timings=timings, trace_id=trace_id, timestamp=now,
        )

    # 2. Immediate voice stop phrase
    if is_stop_phrase(effective_message):
        active = workflow_engine.latest_for_session(session_id)
        if active and _workflow_is_active(active.status):
            workflow_engine.cancel(active.id)
            reply = say("action_cancelled", session_id=session_id)
        else:
            reply = say("cancelled_nothing", session_id=session_id)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id, "voice_stop": True})
        return TurnResult(
            response=reply, session_id=session_id, intent="WORKFLOW_CONTROL",
            execution_path=ExecutionPath.FAST, timings=timings, trace_id=trace_id, timestamp=now,
        )

    # 3. Dangling ending / incomplete utterance check
    if looks_incomplete(effective_message):
        reply = say("voice_incomplete", session_id=session_id)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        save_message(session_id, "assistant", reply, metadata={"timings": timings, "trace_id": trace_id, "incomplete": True})
        return TurnResult(
            response=reply, session_id=session_id, intent=Intent.GENERAL_CHAT,
            execution_path=ExecutionPath.FAST, timings=timings, trace_id=trace_id, timestamp=now,
        )

    # 4. Potentially destructive commands check
    if not getattr(turn_state, "is_confirmed", False) and is_potentially_destructive(effective_message, ""):
        gate = get_confirmation_gate()
        gate.register(session_id, effective_message, Intent.FILE_OPERATION)
        read_back = say("voice_read_back", text=effective_message, session_id=session_id)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        save_message(session_id, "assistant", read_back, metadata={"timings": timings, "trace_id": trace_id, "gated": True})
        return TurnResult(
            response=read_back, session_id=session_id, intent=Intent.FILE_OPERATION,
            execution_path=ExecutionPath.FAST, timings=timings, trace_id=trace_id, timestamp=now,
            requires_confirmation=True,
        )

    return None


async def check_voice_post_classification(
    effective_message: str,
    routed: Intent,
    session_id: str,
    source: str,
    turn_state: Any,
    exec_path: Any,
    t_chat_start: float,
    timings: dict,
    trace_id: str,
) -> Optional[TurnResult]:
    """Post-classification voice gate: low-confidence or destructive read-back."""
    if source != "voice":
        return None

    gate = get_confirmation_gate()
    min_conf = float(os.getenv("JARVIS_VOICE_MIN_CONF", "0.55"))
    stt_conf = getattr(turn_state, "stt_confidence", None) if turn_state else None
    is_low_conf = (stt_conf is not None and stt_conf < min_conf)
    is_destructive = is_potentially_destructive(effective_message, routed.value)

    if not getattr(turn_state, "is_confirmed", False) and routed != Intent.GENERAL_CHAT and (is_low_conf or is_destructive):
        gate.register(session_id, effective_message, routed)
        read_back = say("voice_read_back", text=effective_message)
        timings["total_turnaround_ms"] = round((time.perf_counter() - t_chat_start) * 1000, 2)
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        save_message(session_id, "assistant", read_back, metadata={"timings": timings, "trace_id": trace_id, "gated": True})
        await manager.broadcast({
            "type": "message",
            "role": "assistant",
            "content": read_back,
            "session_id": session_id,
            "timestamp": now,
            "timings": timings,
            "trace_id": trace_id,
        })
        return TurnResult(
            response=read_back,
            session_id=session_id,
            intent=routed,
            execution_path=exec_path,
            timings=timings,
            trace_id=trace_id,
            timestamp=now,
            requires_confirmation=True,
        )

    return None

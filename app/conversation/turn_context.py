"""
app/conversation/turn_context.py - Structured context and result objects for turn execution.

Part of Block B refactoring: replaces loose parameters across pipeline stages with
structured TurnContext and TurnResult dataclasses.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, Any, Callable, Dict


@dataclass
class TurnContext:
    """Carries turn-scoped state across pipeline stages."""
    session_id: str
    user_id: str
    raw_message: str
    effective_message: str
    source: str = "text"
    trace_id: str = ""
    start_time: float = field(default_factory=time.perf_counter)
    timings: Dict[str, Any] = field(default_factory=dict)
    turn_state: Optional[Any] = None
    token_sink: Optional[Callable] = None
    exec_path: Any = "STANDARD"
    memory_context: Optional[Any] = None
    intent_result: Optional[Any] = None
    routed_intent: Optional[Any] = None
    requires_confirmation: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self.start_time) * 1000, 2)

    def mark_time(self, stage_name: str, start_ts: float) -> float:
        dur = round((time.perf_counter() - start_ts) * 1000, 2)
        self.timings[stage_name] = dur
        return dur

    def to_result(
        self,
        response: str,
        intent: Any = None,
        execution_path: Any = None,
        model_used: Optional[str] = None,
        fallback_used: bool = False,
        requires_confirmation: Optional[bool] = None,
    ) -> "TurnResult":
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        self.timings["total_turnaround_ms"] = self.elapsed_ms()
        
        final_intent = intent if intent is not None else (self.routed_intent or "GENERAL_CHAT")
        final_exec = execution_path if execution_path is not None else self.exec_path
        final_req_conf = requires_confirmation if requires_confirmation is not None else self.requires_confirmation

        return TurnResult(
            response=response,
            session_id=self.session_id,
            intent=final_intent,
            execution_path=final_exec,
            timings=self.timings,
            trace_id=self.trace_id,
            timestamp=now,
            model_used=model_used,
            fallback_used=fallback_used,
            requires_confirmation=final_req_conf,
        )


@dataclass
class TurnResult:
    """Final output of a processed turn."""
    response: str
    session_id: str
    intent: Any = "GENERAL_CHAT"
    execution_path: Any = "standard"
    timings: Dict[str, Any] = field(default_factory=dict)
    trace_id: str = ""
    timestamp: str = ""
    model_used: Optional[str] = None
    fallback_used: bool = False
    requires_confirmation: bool = False

"""
app/conversation/deps.py - Explicit dependency container for turn execution.

Part of Block B refactoring: replaces dynamic sys.modules.get("app.main") lookups
with an explicit, test-injectable Deps object.
"""

import sys
from dataclasses import dataclass
from typing import Optional, Callable, Any


def _is_mock(obj: Any) -> bool:
    return hasattr(obj, "assert_called") or hasattr(obj, "side_effect") or hasattr(obj, "_mock_name")


def _resolve_from_sys(attr: str) -> Any:
    for mod_name in ("main", "app.main"):
        mod = sys.modules.get(mod_name)
        if mod:
            val = getattr(mod, attr, None)
            if val is not None and _is_mock(val):
                return val
    for mod_name in ("app.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod:
            val = getattr(mod, attr, None)
            if val is not None:
                return val
    return None


@dataclass
class Deps:
    """Explicit dependency injection container for J.A.R.V.I.S. pipeline."""
    classify_intent: Optional[Callable] = None
    ask_ollama: Optional[Callable] = None
    clear_events: Optional[Callable] = None
    context_manager: Optional[Any] = None
    suggestion_engine: Optional[Any] = None
    handle_phase3_intent: Optional[Callable] = None
    tool_registry: Optional[Any] = None
    memory_store: Optional[Any] = None

    def get_classify_intent(self) -> Callable:
        if self.classify_intent is not None:
            return self.classify_intent
        target = _resolve_from_sys("classify_intent")
        if target is not None:
            return target
        from app.conversation.intent_router import classify
        return classify

    def get_ask_ollama(self, default_fn: Callable) -> Callable:
        if self.ask_ollama is not None:
            return self.ask_ollama
        for mod_name in ("main", "app.main"):
            mod = sys.modules.get(mod_name)
            if mod:
                val = getattr(mod, "ask_ollama", None)
                if val is not None and _is_mock(val):
                    return val
        for mod_name in ("app.main", "main"):
            mod = sys.modules.get(mod_name)
            if mod:
                val = getattr(mod, "ask_ollama", None)
                if val is not None and val is not default_fn:
                    return val
        return default_fn

    def get_clear_events(self) -> Callable:
        if self.clear_events is not None:
            return self.clear_events
        target = _resolve_from_sys("clear_events")
        if target is not None:
            return target
        try:
            from app.memory.memory import clear_events
        except ImportError:
            from memory import clear_events
        return clear_events

    def get_context_manager(self) -> Any:
        if self.context_manager is not None:
            return self.context_manager
        target = _resolve_from_sys("context_manager")
        if target is not None:
            return target
        from app.conversation.context_manager import context_manager
        return context_manager

    def get_suggestion_engine(self) -> Any:
        if self.suggestion_engine is not None:
            return self.suggestion_engine
        target = _resolve_from_sys("suggestion_engine")
        if target is not None:
            return target
        try:
            from app.automation.suggestion_engine import suggestion_engine
        except ImportError:
            from suggestion_engine import suggestion_engine
        return suggestion_engine

    def get_handle_phase3_intent(self, default_fn: Callable) -> Callable:
        if self.handle_phase3_intent is not None:
            return self.handle_phase3_intent
        for mod_name in ("main", "app.main"):
            mod = sys.modules.get(mod_name)
            if mod:
                val = getattr(mod, "_handle_phase3_intent", None)
                if val is not None and _is_mock(val):
                    return val
        for mod_name in ("app.main", "main"):
            mod = sys.modules.get(mod_name)
            if mod:
                val = getattr(mod, "_handle_phase3_intent", None)
                if val is not None and val is not default_fn:
                    return val
        return default_fn


_DEFAULT_DEPS = Deps()


def get_default_deps() -> Deps:
    return _DEFAULT_DEPS

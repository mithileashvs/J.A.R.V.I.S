"""
JARVIS Conversation Package.

Provides intent classification and routing, conversational context management,
reference/entity resolution, and multi-modal context assembly.
"""

from . import intent_router
from . import context_engine
from . import context_manager
from . import entity_resolver

__all__ = [
    "intent_router",
    "context_engine",
    "context_manager",
    "entity_resolver",
]

"""
JARVIS Core Prompts and Persona Instructions (Compatibility Facade).
Single source of truth is now app.ai.persona.
"""

from app.ai.persona import (
    SYSTEM_PERSONA,
    FAST_PERSONA,
    AGENT_INSTRUCTIONS,
    FAST_AGENT_INSTRUCTIONS,
    SESSION_INSTRUCTION,
    build_unified_system_prompt,
    build_fast_system_prompt,
    persona_filter,
    StreamingPersonaFilter,
    speak_policy,
)

__all__ = [
    "SYSTEM_PERSONA",
    "FAST_PERSONA",
    "AGENT_INSTRUCTIONS",
    "FAST_AGENT_INSTRUCTIONS",
    "SESSION_INSTRUCTION",
    "build_unified_system_prompt",
    "build_fast_system_prompt",
    "persona_filter",
    "StreamingPersonaFilter",
    "speak_policy",
]

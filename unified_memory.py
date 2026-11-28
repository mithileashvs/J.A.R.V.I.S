"""
Compatibility facade for app.memory.unified_memory.
"""
from app.memory.unified_memory import (
    MemoryCategory,
    MemoryItem,
    UnifiedMemoryEngine,
    init_unified_memory_db,
    unified_memory,
)

__all__ = [
    "MemoryCategory",
    "MemoryItem",
    "UnifiedMemoryEngine",
    "init_unified_memory_db",
    "unified_memory",
]

"""
JARVIS Memory Package.

Provides SQLite persistence for conversation transcripts, sessions, reminders,
notes, system events, and project facts.
"""
import sys
import app.memory.memory as memory
import app.memory.project_memory as project_memory
import app.memory.unified_memory as unified_memory

# Ensure all legacy and canonical import paths resolve to the exact same module instances
sys.modules["memory"] = memory
sys.modules["memory.memory"] = memory
sys.modules["memory.project_memory"] = project_memory
sys.modules["project_memory"] = project_memory
sys.modules["unified_memory"] = unified_memory
sys.modules["memory.unified_memory"] = unified_memory

for _k, _v in memory.__dict__.items():
    if not _k.startswith("__"):
        globals()[_k] = _v

__all__ = [
    "memory",
    "project_memory",
    "unified_memory",
]

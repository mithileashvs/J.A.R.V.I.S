"""Backward-compatibility facade for app.memory.project_memory."""
import sys
import app.memory.project_memory as _target

sys.modules["project_memory"] = _target
sys.modules[__name__] = _target

from app.memory.project_memory import *

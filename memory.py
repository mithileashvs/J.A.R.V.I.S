"""Backward-compatibility facade for app.memory.memory."""
import sys
import app.memory.memory as _target

sys.modules["memory"] = _target
sys.modules[__name__] = _target

from app.memory.memory import *

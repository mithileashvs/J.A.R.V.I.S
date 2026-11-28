"""Backward-compatibility facade for app.core.task_planner."""
import sys
import app.core.task_planner as _target

sys.modules["core.task_planner"] = _target
sys.modules[__name__] = _target

from app.core.task_planner import *

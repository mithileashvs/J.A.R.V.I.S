"""Backward-compatibility facade for app.ai.code_task."""
import sys
import app.ai.code_task as _target

sys.modules["code_task"] = _target
sys.modules[__name__] = _target

from app.ai.code_task import *

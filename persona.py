"""Backward-compatibility facade for app.ai.persona."""
import sys
import app.ai.persona as _target

sys.modules["persona"] = _target
sys.modules[__name__] = _target

from app.ai.persona import *

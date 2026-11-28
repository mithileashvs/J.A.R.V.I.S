"""Backward-compatibility facade for app.ai.reasoning_sanitizer."""
import sys
import app.ai.reasoning_sanitizer as _target

sys.modules["reasoning_sanitizer"] = _target
sys.modules[__name__] = _target

from app.ai.reasoning_sanitizer import *

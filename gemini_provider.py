"""Backward-compatibility facade for app.ai.gemini_provider."""
import sys
import app.ai.gemini_provider as _target

sys.modules["gemini_provider"] = _target
sys.modules[__name__] = _target

from app.ai.gemini_provider import *

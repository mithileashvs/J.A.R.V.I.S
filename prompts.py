"""Backward-compatibility facade for app.ai.prompts."""
import sys
import app.ai.prompts as _target

sys.modules["prompts"] = _target
sys.modules[__name__] = _target

from app.ai.prompts import *

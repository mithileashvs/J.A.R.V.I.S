"""Backward-compatibility facade for app.ai.model_selector."""
import sys
import app.ai.model_selector as _target

sys.modules["model_selector"] = _target
sys.modules[__name__] = _target

from app.ai.model_selector import *

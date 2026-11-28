"""Backward-compatibility facade for app.automation.suggestion_engine."""
import sys
import app.automation.suggestion_engine as _target

sys.modules["suggestion_engine"] = _target
sys.modules[__name__] = _target

from app.automation.suggestion_engine import *

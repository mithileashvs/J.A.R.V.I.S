"""Backward-compatibility facade for app.automation.proactive_engine."""
import sys
import app.automation.proactive_engine as _target

sys.modules["proactive_engine"] = _target
sys.modules[__name__] = _target

from app.automation.proactive_engine import *

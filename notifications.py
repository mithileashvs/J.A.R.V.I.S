"""Backward-compatibility facade for app.automation.notifications."""
import sys
import app.automation.notifications as _target

sys.modules["app.automation.notifications"] = _target
sys.modules[__name__] = _target

from app.automation.notifications import *

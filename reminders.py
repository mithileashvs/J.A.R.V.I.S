"""Backward-compatibility facade for app.automation.reminders."""
import sys
import app.automation.reminders as _target

sys.modules["reminders"] = _target
sys.modules[__name__] = _target

from app.automation.reminders import *

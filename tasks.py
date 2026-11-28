"""Backward-compatibility facade for app.automation.tasks."""
import sys
import app.automation.tasks as _target

sys.modules["app.automation.tasks"] = _target
sys.modules[__name__] = _target

from app.automation.tasks import *

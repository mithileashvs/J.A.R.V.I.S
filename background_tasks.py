"""Backward-compatibility facade for app.automation.background_tasks."""
import sys
import app.automation.background_tasks as _target

sys.modules["background_tasks"] = _target
sys.modules[__name__] = _target

from app.automation.background_tasks import *

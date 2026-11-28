"""Backward-compatibility facade for app.automation.workflows."""
import sys
import app.automation.workflows as _target

sys.modules["workflows"] = _target
sys.modules[__name__] = _target

from app.automation.workflows import *

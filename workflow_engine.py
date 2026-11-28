"""Backward-compatibility facade for app.automation.workflow_engine."""
import sys
import app.automation.workflow_engine as _target

sys.modules["workflow_engine"] = _target
sys.modules[__name__] = _target

from app.automation.workflow_engine import *

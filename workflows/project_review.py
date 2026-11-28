"""Backward-compatibility facade for app.automation.workflows.project_review."""
import sys
import app.automation.workflows.project_review as _target

sys.modules["workflows.project_review"] = _target
sys.modules[__name__] = _target

from app.automation.workflows.project_review import *

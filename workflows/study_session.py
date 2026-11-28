"""Backward-compatibility facade for app.automation.workflows.study_session."""
import sys
import app.automation.workflows.study_session as _target

sys.modules["workflows.study_session"] = _target
sys.modules[__name__] = _target

from app.automation.workflows.study_session import *

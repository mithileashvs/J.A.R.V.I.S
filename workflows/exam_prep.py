"""Backward-compatibility facade for app.automation.workflows.exam_prep."""
import sys
import app.automation.workflows.exam_prep as _target

sys.modules["workflows.exam_prep"] = _target
sys.modules[__name__] = _target

from app.automation.workflows.exam_prep import *

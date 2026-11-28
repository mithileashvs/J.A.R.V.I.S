"""Backward-compatibility facade for app.projects.project_detector."""
import sys
import app.projects.project_detector as _target

sys.modules["project_detector"] = _target
sys.modules[__name__] = _target

from app.projects.project_detector import *

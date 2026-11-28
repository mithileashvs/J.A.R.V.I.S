"""Backward-compatibility facade for app.projects.project_health."""
import sys
import app.projects.project_health as _target

sys.modules["project_health"] = _target
sys.modules[__name__] = _target

from app.projects.project_health import *

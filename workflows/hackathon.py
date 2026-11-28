"""Backward-compatibility facade for app.automation.workflows.hackathon."""
import sys
import app.automation.workflows.hackathon as _target

sys.modules["workflows.hackathon"] = _target
sys.modules[__name__] = _target

from app.automation.workflows.hackathon import *

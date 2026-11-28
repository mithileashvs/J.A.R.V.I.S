"""Backward-compatibility facade for app.assistants.hackathon_assistant."""
import sys
import app.assistants.hackathon_assistant as _target

sys.modules["assistants.hackathon_assistant"] = _target
sys.modules[__name__] = _target

from app.assistants.hackathon_assistant import *

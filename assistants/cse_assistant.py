"""Backward-compatibility facade for app.assistants.cse_assistant."""
import sys
import app.assistants.cse_assistant as _target

sys.modules["assistants.cse_assistant"] = _target
sys.modules[__name__] = _target

from app.assistants.cse_assistant import *

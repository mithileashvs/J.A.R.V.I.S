"""Backward-compatibility facade for app.assistants.study_assistant."""
import sys
import app.assistants.study_assistant as _target

# Register under both module names in sys.modules
sys.modules["assistants.study_assistant"] = _target
sys.modules[__name__] = _target

# Also re-export all attributes to guarantee immediate symbol resolution
from app.assistants.study_assistant import *

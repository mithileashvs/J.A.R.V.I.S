"""Backward-compatibility facade for app.assistants.developer_assistant."""
import sys
import app.assistants.developer_assistant as _target

sys.modules["assistants.developer_assistant"] = _target
sys.modules[__name__] = _target

from app.assistants.developer_assistant import *

"""Backward-compatibility facade for app.conversation.context_engine."""
import sys
import app.conversation.context_engine as _target

sys.modules["context_engine"] = _target
sys.modules[__name__] = _target

from app.conversation.context_engine import *

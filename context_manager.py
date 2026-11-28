"""Backward-compatibility facade for app.conversation.context_manager."""
import sys
import app.conversation.context_manager as _target

sys.modules["context_manager"] = _target
sys.modules[__name__] = _target

from app.conversation.context_manager import *

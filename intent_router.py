"""Backward-compatibility facade for app.conversation.intent_router."""
import sys
import app.conversation.intent_router as _target

sys.modules["intent_router"] = _target
sys.modules[__name__] = _target

from app.conversation.intent_router import *

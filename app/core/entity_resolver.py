"""Backward-compatibility facade for app.conversation.entity_resolver."""
import sys
import app.conversation.entity_resolver as _target

sys.modules["app.core.entity_resolver"] = _target
sys.modules[__name__] = _target

from app.conversation.entity_resolver import *

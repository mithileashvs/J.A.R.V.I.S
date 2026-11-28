"""Backward-compatibility facade for app.core.session_context."""
import sys
import app.core.session_context as _target

sys.modules["core.session_context"] = _target
sys.modules[__name__] = _target

from app.core.session_context import *

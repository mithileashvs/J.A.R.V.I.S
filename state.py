"""Backward-compatibility facade for app.core.state."""
import sys
import app.core.state as _target

sys.modules["state"] = _target
sys.modules[__name__] = _target

from app.core.state import *

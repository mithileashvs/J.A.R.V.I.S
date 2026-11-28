"""Backward-compatibility facade for app.core.debug_mode."""
import sys
import app.core.debug_mode as _target

sys.modules["debug_mode"] = _target
sys.modules[__name__] = _target

from app.core.debug_mode import *

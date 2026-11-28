"""Backward-compatibility facade for app.core.awareness."""
import sys
import app.core.awareness as _target

sys.modules["awareness"] = _target
sys.modules[__name__] = _target

from app.core.awareness import *

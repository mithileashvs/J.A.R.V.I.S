"""Backward-compatibility facade for app.core.confidence."""
import sys
import app.core.confidence as _target

sys.modules["core.confidence"] = _target
sys.modules[__name__] = _target

from app.core.confidence import *

"""Backward-compatibility facade for app.core.reference_resolver."""
import sys
import app.core.reference_resolver as _target

sys.modules["core.reference_resolver"] = _target
sys.modules[__name__] = _target

from app.core.reference_resolver import *

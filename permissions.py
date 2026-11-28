"""Backward-compatibility facade for app.tools.permissions."""
import sys
import app.tools.permissions as _target

sys.modules["permissions"] = _target
sys.modules[__name__] = _target

from app.tools.permissions import *

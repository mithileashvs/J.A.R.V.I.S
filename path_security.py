"""Backward-compatibility facade for app.security.path_security."""
import sys
import app.security.path_security as _target

sys.modules["app.security.path_security"] = _target
sys.modules[__name__] = _target

from app.security.path_security import *

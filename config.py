"""Backward-compatibility facade for app.config."""
import sys
import app.config as _target

sys.modules["config"] = _target
sys.modules["app.core.config"] = _target
sys.modules[__name__] = _target

from app.config import *

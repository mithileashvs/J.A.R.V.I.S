"""Backward-compatibility facade for app.tools.screen_tools."""
import sys
import app.tools.screen_tools as _target

sys.modules["screen_tools"] = _target
sys.modules[__name__] = _target

from app.tools.screen_tools import *

"""Backward-compatibility facade for app.tools.terminal_tools."""
import sys
import app.tools.terminal_tools as _target

sys.modules["terminal_tools"] = _target
sys.modules[__name__] = _target

from app.tools.terminal_tools import *

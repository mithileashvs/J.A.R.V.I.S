"""Backward-compatibility facade for app.tools.git_tools."""
import sys
import app.tools.git_tools as _target

sys.modules["git_tools"] = _target
sys.modules[__name__] = _target

from app.tools.git_tools import *

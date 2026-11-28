"""Backward-compatibility facade for app.tools.tool_registry."""
import sys
import app.tools.tool_registry as _target

sys.modules["tool_registry"] = _target
sys.modules[__name__] = _target

from app.tools.tool_registry import *

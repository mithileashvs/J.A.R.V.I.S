"""Backward-compatibility facade for app.tools.code_analysis."""
import sys
import app.tools.code_analysis as _target

sys.modules["code_analysis"] = _target
sys.modules[__name__] = _target

from app.tools.code_analysis import *

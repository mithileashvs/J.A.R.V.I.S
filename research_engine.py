"""Backward-compatibility facade for app.tools.research_engine."""
import sys
import app.tools.research_engine as _target

sys.modules["app.tools.research_engine"] = _target
sys.modules[__name__] = _target

from app.tools.research_engine import *

"""Backward-compatibility facade for app.tools.file_ops."""
import sys
import app.tools.file_ops as _target

sys.modules["file_ops"] = _target
sys.modules[__name__] = _target

from app.tools.file_ops import *

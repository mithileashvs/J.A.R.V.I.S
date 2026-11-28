"""Backward-compatibility facade for app.tools.tools."""
import sys
import app.tools.tools as _target

sys.modules["tools"] = _target
sys.modules[__name__] = _target

for _k, _v in _target.__dict__.items():
    if not _k.startswith("__"):
        globals()[_k] = _v

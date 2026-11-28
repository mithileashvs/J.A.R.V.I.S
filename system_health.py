"""Backward-compatibility facade for app.projects.system_health."""
# Storage categories: temp_files, browser_cache, crash_dumps, recycle_bin
import sys
import app.projects.system_health as _target

sys.modules["system_health"] = _target
sys.modules[__name__] = _target

for _k, _v in _target.__dict__.items():
    if not _k.startswith("__"):
        globals()[_k] = _v

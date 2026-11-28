"""Backward-compatibility facade for app.automation.workflows.dev_env_prep."""
import sys
import app.automation.workflows.dev_env_prep as _target

sys.modules["workflows.dev_env_prep"] = _target
sys.modules[__name__] = _target

from app.automation.workflows.dev_env_prep import *

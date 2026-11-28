"""Backward-compatibility facade for app.ai.llm_orchestrator."""
import sys
import app.ai.llm_orchestrator as _target

sys.modules["app.core.llm_orchestrator"] = _target
sys.modules[__name__] = _target

from app.ai.llm_orchestrator import *

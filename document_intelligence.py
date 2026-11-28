"""Backward-compatibility facade for app.tools.document_intelligence."""
import sys
import app.tools.document_intelligence as _target

sys.modules["document_intelligence"] = _target
sys.modules[__name__] = _target

from app.tools.document_intelligence import *

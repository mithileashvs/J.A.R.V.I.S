"""
JARVIS Tools Package.

Provides tool registration, permission hierarchy and confirmation gating,
path-traversal-safe file operations, git inspection, safe terminal execution,
OCR and desktop screen analysis, and AST code analysis.
"""

from . import permissions
from . import file_ops
from . import git_tools
from . import terminal_tools
from . import screen_tools
from . import code_analysis
from . import document_intelligence
from . import action_lifecycle
import sys
from . import tools
from . import tool_registry

sys.modules["tools"] = tools

for _k, _v in tools.__dict__.items():
    if not _k.startswith("__"):
        globals()[_k] = _v

__all__ = [
    "permissions",
    "file_ops",
    "git_tools",
    "terminal_tools",
    "screen_tools",
    "code_analysis",
    "document_intelligence",
    "action_lifecycle",
    "tools",
    "tool_registry",
]

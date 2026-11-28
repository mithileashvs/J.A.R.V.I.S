"""
JARVIS Projects and System Health Package.

Contains project detection and structure analysis, project health monitoring,
and host system telemetry / diagnostic health checks.
"""

from . import project_detector
from . import project_health
from . import system_health

__all__ = [
    "project_detector",
    "project_health",
    "system_health",
]

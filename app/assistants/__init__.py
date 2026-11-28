"""
JARVIS Domain Assistants Package.

Exposes specialized domain assistants:
- cse_assistant: Computer Science & Engineering static reference and prompt builders.
- developer_assistant: Developer mode state tracking and debug investigation formatting.
- hackathon_assistant: Hackathon idea generation, problem statement analysis, and MVP breakdown.
- study_assistant: Study topic tracking, quizzes, flashcards, and revision schedules.
"""

from . import cse_assistant
from . import developer_assistant
from . import hackathon_assistant
from . import study_assistant

__all__ = [
    "cse_assistant",
    "developer_assistant",
    "hackathon_assistant",
    "study_assistant",
]

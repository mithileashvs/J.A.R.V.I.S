"""
app/conversation/handlers - Modular intent handlers for phase 3 intents.

Part of Block B refactoring: decomposes the monolithic _handle_phase3_intent
function into discrete, testable intent handlers.
"""

from typing import Callable, Dict, Any, Awaitable, Optional
from app.conversation.intent_router import Intent

# Type definition for intent handlers
IntentHandler = Callable[
    [Intent, Any, str, str, Optional[Any]],
    Awaitable[str]
]

HANDLERS: Dict[Intent, IntentHandler] = {}


def register_handler(intent: Intent, handler: IntentHandler) -> None:
    """Register an intent handler."""
    HANDLERS[intent] = handler


from app.conversation.handlers.git_handler import handle_git, check_github_inspection
from app.conversation.handlers.terminal_handler import handle_terminal
from app.conversation.handlers.reminders_handler import handle_reminders
from app.conversation.handlers.research_handler import handle_web_search, handle_research
from app.conversation.handlers.study_handler import handle_dsa, handle_interview
from app.conversation.handlers.exam_handler import handle_study
from app.conversation.handlers.hackathon_handler import handle_hackathon
from app.conversation.handlers.devenv_handler import handle_code_generation, handle_developer_mode
from app.conversation.handlers.memory_handler import handle_project_memory
from app.conversation.handlers.system_handler import (
    handle_system_security,
    handle_system_storage,
    handle_system_monitor,
    handle_app_launch,
    handle_app_close,
)
from app.conversation.handlers.project_handler import handle_planning, handle_project_analysis
from app.conversation.handlers.debug_handler import handle_debug
from app.conversation.handlers.screen_handler import handle_screen_analysis
from app.conversation.handlers.file_handler import handle_file_operation
from app.conversation.handlers.code_handler import handle_code_analysis, handle_code_explanation
register_handler(Intent.GIT, handle_git)
register_handler(Intent.TERMINAL, handle_terminal)
register_handler(Intent.REMINDER, handle_reminders)
register_handler(Intent.WEB_SEARCH, handle_web_search)
register_handler(Intent.RESEARCH, handle_research)
register_handler(Intent.DSA, handle_dsa)
register_handler(Intent.INTERVIEW, handle_interview)
register_handler(Intent.STUDY, handle_study)
register_handler(Intent.HACKATHON, handle_hackathon)
register_handler(Intent.CODE_GENERATION, handle_code_generation)
register_handler(Intent.DEVELOPER_MODE, handle_developer_mode)
register_handler(Intent.PROJECT_MEMORY, handle_project_memory)
register_handler(Intent.SYSTEM_SECURITY, handle_system_security)
register_handler(Intent.SYSTEM_STORAGE, handle_system_storage)
register_handler(Intent.SYSTEM_MONITOR, handle_system_monitor)
register_handler(Intent.APP_LAUNCH, handle_app_launch)
register_handler(Intent.APP_CLOSE, handle_app_close)
register_handler(Intent.PLANNING, handle_planning)
register_handler(Intent.PROJECT_ANALYSIS, handle_project_analysis)
register_handler(Intent.DEBUG, handle_debug)
register_handler(Intent.CODE_ANALYSIS, handle_code_analysis)
register_handler(Intent.CODE_EXPLANATION, handle_code_explanation)
register_handler(Intent.SCREEN_ANALYSIS, handle_screen_analysis)
register_handler(Intent.FILE_OPERATION, handle_file_operation)


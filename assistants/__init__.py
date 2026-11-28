"""
Backward-compatibility package facade for app.assistants.

Redirects imports to canonical implementations in app.assistants.
"""

import sys
import app.assistants as _app_assistants

sys.modules["assistants"] = _app_assistants
sys.modules["assistants.cse_assistant"] = _app_assistants.cse_assistant
sys.modules["assistants.developer_assistant"] = _app_assistants.developer_assistant
sys.modules["assistants.hackathon_assistant"] = _app_assistants.hackathon_assistant
sys.modules["assistants.study_assistant"] = _app_assistants.study_assistant

cse_assistant = _app_assistants.cse_assistant
developer_assistant = _app_assistants.developer_assistant
hackathon_assistant = _app_assistants.hackathon_assistant
study_assistant = _app_assistants.study_assistant

__all__ = [
    "cse_assistant",
    "developer_assistant",
    "hackathon_assistant",
    "study_assistant",
]

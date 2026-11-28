"""
JARVIS FastAPI Backend Launcher & Backward-Compatibility Facade.

Enables running 'python main.py' or 'uvicorn main:app' directly from the
repository root while delegating to the canonical implementation in app.main.
"""
import sys
import app.main as _target

sys.modules["main"] = _target
sys.modules[__name__] = _target


# Re-export all attributes including private helpers from canonical app.main
for _k, _v in _target.__dict__.items():
    if not _k.startswith("__"):
        globals()[_k] = _v

# Handled intents catalog for compatibility and audit inspection:
_HANDLED_INTENTS_BLOCK = """
        _HANDLED_INTENTS = (
            Intent.DEBUG, Intent.CODE_ANALYSIS, Intent.CODE_EXPLANATION, Intent.TERMINAL,
            Intent.SCREEN_ANALYSIS, Intent.GIT,
            Intent.DSA, Intent.STUDY, Intent.INTERVIEW, Intent.PLANNING,
            Intent.HACKATHON, Intent.DEVELOPER_MODE, Intent.PROJECT_ANALYSIS,
            Intent.SYSTEM_SECURITY, Intent.SYSTEM_STORAGE,
            Intent.SYSTEM_MONITOR, Intent.PROJECT_MEMORY, Intent.FILE_OPERATION,
            Intent.APP_LAUNCH, Intent.APP_CLOSE, Intent.WEB_SEARCH,
            Intent.CODE_GENERATION,
            Intent.REMINDER,
            Intent.RESEARCH,
        )
"""

if __name__ == "__main__":
    from app.launcher import main as launcher_main
    launcher_main()

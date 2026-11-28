"""
Phase 6 concrete workflow kinds. Each module here registers one
WorkflowKindSpec with workflow_engine.workflow_engine — see
project_review.py for the reference implementation. Importing this
package registers every kind; main.py imports it once at startup
(mirroring how tool_registry.py builds its default registry at import
time).
"""

from . import project_review  # noqa: F401  (registers "project_review" on import)
from . import dev_env_prep  # noqa: F401  (registers "dev_env_prep" on import)
from . import exam_prep  # noqa: F401  (registers "exam_prep" on import)
from . import hackathon  # noqa: F401  (registers "hackathon_project" on import)
from . import study_session  # noqa: F401  (registers "study_session" on import)

# BUG FIX: code_task.py lives at the repo ROOT (next to main.py), not
# under workflows/ like every other module above — so it needs an
# absolute import, not "from . import code_task" (which would look
# for workflows/code_task.py and fail). Confirmed missing here was a
# live bug, not just a style inconsistency: main.py's CODE_EXPLANATION
# branch calls workflow_engine.create_workflow("code_task", ...)
# whenever a message matches _save_run_words ("save", "run it", "run
# this", "execute", "test it", ...) — e.g. "write a function, save it,
# and run it" — and until this import ran, no "code_task"
# WorkflowKindSpec existed. create_workflow() raises a bare ValueError
# in that case, and the /chat handler's surrounding try/finally has no
# except clause (only a finally that resets state to IDLE) — so that
# ValueError propagated straight out as a raw 500. For a voice-
# originated request this meant JARVIS erroring out silently instead
# of speaking a response, for a request that has nothing to do with
# any tool needing a confirmation gate. Reproduced live before this
# fix: workflow_engine.available_kinds() was
# ['dev_env_prep','exam_prep','hackathon_project','project_review',
# 'study_session'] — "code_task" absent — and
# create_workflow("code_task", ...) raised exactly that ValueError.
try:
    from app.ai import code_task  # noqa: F401
except ImportError:
    import code_task  # noqa: F401

__all__ = ["project_review", "dev_env_prep", "exam_prep", "hackathon", "study_session", "code_task"]

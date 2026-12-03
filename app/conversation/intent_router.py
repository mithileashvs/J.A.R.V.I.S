"""
JARVIS intent router.

Classifies a user message into one of a fixed set of intents using
Ollama's structured JSON output (format=<json schema>), instead of
hundreds of fragile keyword checks. The router only classifies — it
does not decide *how* to fulfil an intent; that's for whatever
subsystem reads its output (main.py, future per-intent handlers).

Only GENERAL_CHAT is meaningfully implemented end-to-end today (it's
what the existing /chat and voice pipeline already do). Every other
intent in the taxonomy below is real and gets classified correctly,
but most don't have a subsystem behind them yet (project memory,
debug mode, terminal, etc. are later phases) — routing to them
currently falls back to GENERAL_CHAT with a note, rather than
pretending to run a phase-3+ feature that doesn't exist.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

import ollama  # noqa: F401 - re-exported for tests

from app.config import TEXT_MODEL

logger = logging.getLogger("jarvis-intent")

# Section 8: model name now comes from config.py (JARVIS_TEXT_MODEL)
# instead of being duplicated/hardcoded in every module that talks to
# Ollama.
OLLAMA_MODEL = TEXT_MODEL


class Intent(str, Enum):
    GENERAL_CHAT = "GENERAL_CHAT"
    CODE_ANALYSIS = "CODE_ANALYSIS"
    CODE_EXPLANATION = "CODE_EXPLANATION"
    DEBUG = "DEBUG"
    PROJECT_ANALYSIS = "PROJECT_ANALYSIS"
    PROJECT_MEMORY = "PROJECT_MEMORY"
    TERMINAL = "TERMINAL"
    GIT = "GIT"
    FILE_OPERATION = "FILE_OPERATION"
    SCREEN_ANALYSIS = "SCREEN_ANALYSIS"
    SYSTEM_MONITOR = "SYSTEM_MONITOR"
    STUDY = "STUDY"
    DSA = "DSA"
    INTERVIEW = "INTERVIEW"
    RESEARCH = "RESEARCH"
    PLANNING = "PLANNING"
    # Phase 5 additions — CSE/study/hackathon student-assistant modes
    # and the Section 7 developer/debugging mode toggle. DSA/INTERVIEW
    # route through the same CSE assistant as general programming
    # questions (assistants/cse_assistant.py); HACKATHON is its own
    # intent because Section 8's capabilities (idea generation,
    # architecture, pitch prep) are a distinct shape of request from
    # ordinary CSE Q&A, not a debugging or study task.
    # Phase 6+: SYSTEM SECURITY + STORAGE CLEANER. Two intents rather
    # than one — "scan my system for threats" and "clean junk files"
    # are different enough in shape (one queries Defender, the other
    # walks the filesystem and can delete) that a single SYSTEM intent
    # would need a second classification step anyway; keeping them
    # separate lets the router's own confidence do that work.
    HACKATHON = "HACKATHON"
    DEVELOPER_MODE = "DEVELOPER_MODE"
    SYSTEM_SECURITY = "SYSTEM_SECURITY"
    SYSTEM_STORAGE = "SYSTEM_STORAGE"
    # Launching a real desktop application ("open Calculator", "open
    # VS Code"). Distinct from TERMINAL (runs a command) and from
    # FILE_OPERATION (reads a file) — see main.py's APP_LAUNCH branch.
    APP_LAUNCH = "APP_LAUNCH"
    # ISSUE #3 item 1 FIX: writing NEW code from a description
    # ("write a C++ binary search", "implement a function that...") is
    # a fundamentally different request from CODE_ANALYSIS/
    # CODE_EXPLANATION (which are both about code that already
    # exists — a file, a snippet, an error). There was previously no
    # bucket for "write me X" at all, so the classifier — a small
    # local model with only CODE_ANALYSIS to reach for — routed it
    # there anyway, and main.py's CODE_ANALYSIS handler correctly (for
    # its actual job) asked for a file to analyze, which read as
    # "incorrectly says it will analyze code" from the requester's
    # side. See main.py's CODE_GENERATION branch and model_selector.py
    # (added to _CODING_INTENTS so this still gets the coding-tuned
    # model, not the general chat model GENERAL_CHAT would have used).
    CODE_GENERATION = "CODE_GENERATION"
    # Real reminder capability (Issue #3 items 4-6 — previously did
    # not exist at all anywhere in this codebase). Covers creating,
    # listing, and cancelling reminders; main.py's REMINDER branch
    # determines which of those three via deterministic keyword
    # checks, the same sub-action pattern SYSTEM_SECURITY/
    # SYSTEM_MONITOR already use — not a second LLM call.
    REMINDER = "REMINDER"
    # Closing a running desktop application ("close Chrome", "quit Notepad").
    APP_CLOSE = "APP_CLOSE"
    # Explicit live web search ("search the web for X", "google X").
    WEB_SEARCH = "WEB_SEARCH"


# Intents with a real subsystem behind them today. Everything else in
# the Intent enum classifies correctly but currently routes back to
# GENERAL_CHAT — see route_intent() below. Update this set as later
# phases land real handlers.
#
# Phase 3: DEBUG -> debug_mode.py's Investigation via the
# debug_investigation tool; CODE_ANALYSIS -> code_analysis.py's
# analyze_file via the analyze_code tool; CODE_EXPLANATION ->
# code_analysis.py's explain_code tool; TERMINAL -> a dedicated
# handler in main.py that extracts a command from the message and
# runs it through run_terminal_command's own permission gate (see
# main.py's _handle_phase3_intent). This does NOT bypass DEBUG — a
# "why isn't this working" question still classifies as DEBUG, not
# TERMINAL; TERMINAL is specifically for "run X" / "what does X show"
# requests that name an actual command.
#
# Phase 4 (Feature 1, landed): SCREEN_ANALYSIS -> screen_tools.py's
# analyze_screen via main.py's _handle_phase3_intent (always goes
# through the CONFIRM gate — see tool_registry.py's screen tools).
# Phase 4 (Feature 4, landed): GIT -> git_tools.py's
# status/diff/log/branch/summary/commit-message/merge-conflict
# functions — all SAFE, see git_tools.py's module docstring for why.
# Phase 5: STUDY/DSA/INTERVIEW -> assistants/cse_assistant.py or
# assistants/study_assistant.py (main.py picks based on the message);
# PLANNING -> core/task_planner.py; HACKATHON ->
# assistants/hackathon_assistant.py; DEVELOPER_MODE ->
# assistants/developer_assistant.py (mode toggle, reuses debug_mode.py
# for the actual investigation exactly as DEBUG already does).
# RESEARCH is deliberately left unimplemented — Phase 5's scope is CSE
# study support, not open-ended web research, so it still falls back
# to GENERAL_CHAT rather than pretending to do research it can't.
# PROJECT_ANALYSIS/PROJECT_MEMORY/FILE_OPERATION/SYSTEM_MONITOR still
# fall back to GENERAL_CHAT — their tools exist (Phase 2) but no
# dedicated intent-level handler routes to them yet.
# Phase 6: PROJECT_ANALYSIS -> workflow_engine.py's "project_review"
# workflow kind (workflows/project_review.py) — a bounded, read-only,
# evidence-based multi-step review, not a single tool call. See
# main.py's _handle_phase3_intent for the PROJECT_ANALYSIS branch.
# ROOT CAUSE of "FILE_OPERATION / SYSTEM_MONITOR / PROJECT_MEMORY are
# disconnected": main.py has had full, working handler branches for all
# three in _handle_phase3_intent, and lists all three in its own
# _HANDLED_INTENTS tuple — but route_intent() runs FIRST and downgraded
# them to GENERAL_CHAT because they were missing from this set, making
# those handler branches unreachable dead code. That is also the whole
# of Issue 9: "check my CPU and RAM" classified as SYSTEM_MONITOR, got
# downgraded here, and was answered by the LLM from training data
# instead of by the real psutil-backed system_monitor tool.
#
# APP_LAUNCH is new: there was previously NO intent for "open
# Calculator" at all, so it landed in GENERAL_CHAT and the LLM helpfully
# wrote a calculator program instead of launching one. See main.py's
# APP_LAUNCH branch, which goes through tool_registry's existing
# CONFIRM-gated open_application tool.
#
# RESEARCH is backed by app.tools.research_engine (P2 Phase 2).
_IMPLEMENTED_INTENTS = {
    Intent.GENERAL_CHAT,
    Intent.FILE_OPERATION,
    Intent.SYSTEM_MONITOR,
    Intent.PROJECT_MEMORY,
    Intent.APP_LAUNCH,
    Intent.DEBUG,
    Intent.CODE_ANALYSIS,
    Intent.CODE_EXPLANATION,
    Intent.TERMINAL,
    Intent.SCREEN_ANALYSIS,
    Intent.GIT,
    Intent.STUDY,
    Intent.DSA,
    Intent.INTERVIEW,
    Intent.PLANNING,
    Intent.HACKATHON,
    Intent.DEVELOPER_MODE,
    Intent.PROJECT_ANALYSIS,
    Intent.SYSTEM_SECURITY,
    Intent.SYSTEM_STORAGE,
    Intent.CODE_GENERATION,
    Intent.REMINDER,
    Intent.APP_CLOSE,
    Intent.WEB_SEARCH,
    Intent.RESEARCH,
}

# Tool-touching intents that should be treated as requiring tool use
# downstream, distinct from ones that are pure conversation.
_TOOL_INTENTS = {
    Intent.APP_LAUNCH,
    Intent.APP_CLOSE,
    Intent.WEB_SEARCH,
    Intent.RESEARCH,
    Intent.TERMINAL,
    Intent.GIT,
    Intent.FILE_OPERATION,
    Intent.SCREEN_ANALYSIS,
    Intent.SYSTEM_MONITOR,
    Intent.PROJECT_ANALYSIS,
    Intent.PROJECT_MEMORY,
    Intent.CODE_ANALYSIS,
    Intent.SYSTEM_SECURITY,
    Intent.SYSTEM_STORAGE,
}


@dataclass
class StructuredIntent:
    """Rich deterministic semantic decomposition of a user request (Phase 5 Task B)."""
    primary_objective: str
    secondary_objectives: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    referenced_files: list[str] = field(default_factory=list)
    referenced_projects: list[str] = field(default_factory=list)
    requested_operation: str = "chat"
    constraints: list[str] = field(default_factory=list)
    dependencies: list[dict[str, Any]] = field(default_factory=list)
    required_capabilities: list[str] = field(default_factory=list)
    ambiguity: Optional[str] = None
    risk_classification: str = "READ_ONLY"
    expected_outcome: str = ""
    is_discussion_only: bool = False
    is_conditional: bool = False
    is_correction: bool = False


@dataclass
class IntentResult:
    intent: Intent
    confidence: float
    requires_tools: bool
    requires_confirmation: bool
    raw: Optional[dict] = None
    # Only meaningful when intent == CODE_EXPLANATION — one of
    # code_analysis.py's EXPLANATION_MODES (Section 4/5). None means
    # no mode was explicitly requested/detected; callers should treat
    # that as "use a sensible default", not as an error.
    mode: Optional[str] = None
    structured: Optional[StructuredIntent] = field(default=None, compare=False, repr=False)


_INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": [i.value for i in Intent],
        },
        "confidence": {"type": "number"},
        "mode": {
            "type": ["string", "null"],
            "enum": ["BEGINNER", "LINE_BY_LINE", "TECHNICAL", "INTERVIEW", "EXAM", "ELI5", None],
        },
    },
    "required": ["intent", "confidence"],
}

_SYSTEM_PROMPT = f"""You are an intent classifier for a personal AI assistant.
Classify the user's message into exactly one of these intents:
{', '.join(i.value for i in Intent)}

Guidelines:
- GENERAL_CHAT: greetings, small talk, general questions with no clear category below.
- CODE_GENERATION: writing NEW code from a description — the user wants a program/function/
  snippet written, not an existing file read or explained ("write a C++ binary search",
  "implement a function that reverses a linked list", "give me a Python script that...").
  Use this whenever nothing has been uploaded/referenced to analyze — the request is to
  produce code, not to inspect it.
- CODE_ANALYSIS / CODE_EXPLANATION / DEBUG: about EXISTING code, errors, or "why isn't this
  working" — a file, snippet, or project the user already has. Do NOT use these for a plain
  "write me X" request with nothing existing to analyze — that is CODE_GENERATION.
- REMINDER: creating, listing, or cancelling a reminder ("remind me to X at Y", "what
  reminders do I have", "cancel my reminder about X"). Never route a reminder request to
  STUDY/PLANNING/GENERAL_CHAT — reminders are their own thing.
- PROJECT_ANALYSIS / PROJECT_MEMORY: about the structure, architecture, or facts of the current project.
- TERMINAL: running or explaining shell/terminal commands.
- GIT: git status/diff/log/commits/branches.
- FILE_OPERATION: reading, listing, or modifying files.
- SCREEN_ANALYSIS: about what's currently on screen or in the active window.
- SYSTEM_MONITOR: CPU/memory/process/system health questions.
- STUDY / DSA / INTERVIEW: exam prep, data structures & algorithms, interview practice.
- RESEARCH: open-ended research on a topic.
- PLANNING: project/task planning, milestones, schedules, or multi-step preparation requests
  (e.g. "prepare my environment for the hackathon", "help me prepare for tomorrow's exam").
- HACKATHON: hackathon ideas, problem-statement analysis, architecture/tech-stack recommendations,
  MVP/task breakdown, pitch or demo prep, or judging/risk assessment for a hackathon project.
- DEVELOPER_MODE: explicitly entering/exiting a developer/debugging mode
  ("enter developer mode", "debug this", "explain the error").
- SYSTEM_SECURITY: security/virus/threat scans and Windows Security/Defender status
  ("scan my system for threats", "check my PC for viruses", "is my computer safe?",
  "run a full security scan").
- APP_LAUNCH: opening/launching/starting a desktop APPLICATION by name
  ("open Calculator", "launch VS Code", "start Notepad", "open Chrome").
  Use this even if the user also names a folder or project to open it with.
  Do NOT use CODE_ANALYSIS or GENERAL_CHAT for these — the user wants the
  real program launched, not code about it. Websites are NOT this intent.
- SYSTEM_STORAGE: disk space, storage analysis, junk files, large files, or cleanup
  ("analyze my storage", "what's taking up my storage?", "find junk files",
  "clean temporary files", "how much free space do I have?", "find large files").
- APP_CLOSE: closing/quitting/exiting a running desktop APPLICATION
  ("close Chrome", "quit Notepad", "exit Calculator").
- WEB_SEARCH: explicit live web search for external current info or news
  ("search the web for AI news", "google quantum computing", "search online for X").

If, and only if, the intent is CODE_EXPLANATION, also detect which explanation
mode was requested: BEGINNER, LINE_BY_LINE, TECHNICAL, INTERVIEW, EXAM, or ELI5.
If no mode is clearly implied, set mode to null. For every other intent, mode
must be null.

Respond with JSON only: {{"intent": "<ONE_OF_THE_ABOVE>", "confidence": <0.0-1.0>, "mode": <MODE_OR_null>}}"""


_QUESTION_STARTERS = (
    "what is", "what are", "what does", "what time", "why is", "why does", "how does", "how do", "how can",
    "explain", "define", "describe", "tell me about", "compare", "difference between",
    "can you explain", "who is", "when was", "where is",
    "summarize", "summarise", "give me a summary of", "give me a summary", "briefly explain", "overview of"
)

_EXPLICIT_VERB_ACTIONS = re.compile(
    r"\b(?:open\s+[a-z0-9_-]+|"
    r"launch\s+[a-z0-9_-]+|"
    r"close\s+[a-z0-9_-]+|"
    r"kill\s+[a-z0-9_-]+|"
    r"run\s+[a-z0-9_-]+|"
    r"execute\s+[a-z0-9_-]+|"
    r"create\s+(?:file|folder|dir|project)|"
    r"delete\s+(?:file|folder|dir)|"
    r"write\s+to\s+file|"
    r"remind\s+me|"
    r"set\s+a?\s*reminder|"
    r"git\s+(?:commit|push|pull|status|diff|checkout|branch)|"
    r"take\s+a?\s*screenshot)\b",
    re.IGNORECASE,
)

_ACTION_EXPLANATION_PAT = re.compile(
    r"^(?:how\s+(?:do\s+i|can\s+i|to|does\s+one|would\s+(?:i|you))|"
    r"(?:can\s+you\s+|could\s+you\s+)?explain\s+(?:how\s+(?:to|you\s+would|we\s+would)|what\s+.+\s+does)|"
    r"teach\s+me\s+how\s+to|show\s+me\s+how\s+to|tell\s+me\s+how\s+to|"
    r"what\s+(?:happens|would\s+happen)\s+if\s+|"
    r"what\s+does\s+(?:`[^`]+`|git\s+\w+|rm\s+|del\s+)|"
    r"what\s+is\s+the\s+(?:way|command|method|procedure)\s+to|"
    r"(?:please\s+)?(?:don't|do\s+not|never)\s+(?:open|launch|run|close|delete|execute))\b",
    re.IGNORECASE,
)

_POLITE_ACTION_PREFIX_RE = re.compile(
    r"^(?:(?:please\s+)?(?:can|could|would|will)\s+you\s+(?:please\s+)?|"
    r"(?:i\s+want\s+you\s+to|i\s+need\s+you\s+to|i'd\s+like\s+you\s+to)\s+|"
    r"please\s+|go\s+ahead\s+and\s+)",
    re.IGNORECASE,
)

_ACTION_VERBS = frozenset((
    "open", "launch", "start", "run", "close", "quit", "exit", "kill", "terminate",
    "bring", "fire", "search", "find", "clean", "scan", "check", "show", "write",
    "implement", "debug", "review", "take", "capture"
))


_STRUCT_CONSTRAINT_PATTERNS = [
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid|refrain\s+from|prevent)\s+(?:modify\w*|edit\w*|chang\w*|writ\w*|touch\w*|overwrit\w*)(?:\s+(?:any\s+)?(?:files?|it|them))?\b", re.IGNORECASE), "NO_MODIFY_FILES"),
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid|refrain\s+from)\s+(?:delet\w*|remov\w*|drop\w*|eras\w*|wip\w*|clean\w*)(?:\s+(?:any\s+)?(?:files?|directories|folders?|everything|anything|them))?\b", re.IGNORECASE), "NO_DELETE"),
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid|refrain\s+from)\s+(?:install\w*|pip\s+install|npm\s+install)(?:\s+(?:anything|any\s+\w+|packages?|dependencies|models?|wheels?))?\b", re.IGNORECASE), "NO_INSTALL"),
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid|refrain\s+from)\s+(?:download\w*|pull\w*)(?:\s+(?:anything|any\s+\w+|remote\s+\w+|artifacts?|models?|files?))?\b", re.IGNORECASE), "NO_DOWNLOAD"),
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid|refrain\s+from)\s+(?:run\w*|execut\w*)\s+(?:any\s+)?tests?\b", re.IGNORECASE), "NO_RUN_TESTS"),
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid|refrain\s+from)\s+(?:run\w*|execut\w*)\s+(?:any\s+)?(?:terminal\s+)?(?:commands?|tools?|scripts?|code|terminal|it)\b", re.IGNORECASE), "NO_EXECUTE_COMMANDS"),
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid|refrain\s+from)\s+(?:commit\w*|push\w*)(?:\s+(?:commits?|changes?|upstream|to\s+git))?\b", re.IGNORECASE), "NO_COMMIT_OR_PUSH"),
    (re.compile(r"\b(?:don't|do\s+not|never|without|skip|avoid)\s+(?:stage|staging|git\s+add)(?:\s+(?:anything|files?|them))?\b", re.IGNORECASE), "NO_STAGE"),
    (re.compile(r"\b(?:only\s+inspect|inspect\s+only|only\s+view|read[- ]only|without\s+changing(?:\s+files?)?)\b", re.IGNORECASE), "ONLY_INSPECT"),
]
_FILE_TOKEN_RE = re.compile(r"(?:[a-zA-Z]:[\\/]|[./\\])?[\w./\\-]+\.(?:py|js|ts|tsx|jsx|md|txt|json|yaml|yml|csv|pdf|docx|log|bat|sh|sql)\b", re.IGNORECASE)
_CONDITIONAL_RE = re.compile(r"^\s*if\s+(.+?),\s*(.+?)(?:\s*(?:,?\s*(?:else|otherwise)\s*,?\s*(.+)))?$", re.IGNORECASE)
_CORRECTION_RE = re.compile(r"^(?:actually|wait|sorry|no|correction|instead)[,:\s]+", re.IGNORECASE)


def analyze_structured_intent(
    message: str,
    intent_result: Optional[IntentResult] = None,
) -> StructuredIntent:
    """
    Derive a structured representation (objectives, entities, constraints, dependencies,
    ambiguity, risk, and discussion-vs-execution distinction) from natural-language input.
    Purely deterministic (<1ms, 0 LLM calls).
    """
    text = (message or "").strip()
    lower = text.lower()
    is_discussion = _is_action_explanation_request(text) or bool(
        re.search(r"\b(?:just\s+(?:explain|tell|describe|suggest)|don't\s+(?:actually\s+)?(?:run|execute|apply|do)\s+it)\b", lower)
    )
    is_correction = bool(_CORRECTION_RE.match(text))

    constraints: list[str] = []
    cleaned_for_obj = text
    for pat, cname in _STRUCT_CONSTRAINT_PATTERNS:
        if pat.search(text) and cname not in constraints:
            constraints.append(cname)
        if pat.search(cleaned_for_obj):
            cleaned_for_obj = pat.sub("", cleaned_for_obj)
    # Catch compound "without/skip/avoid <verb1> or <verb2>" negative constraints
    for w_m in re.finditer(r"\b(?:without|skip|avoid|refrain\s+from)\s+([^.!?\n]+)", text, re.IGNORECASE):
        w_tail = w_m.group(1).lower()
        if re.search(r"\b(?:install\w*|pip\s+install|npm\s+install)\b", w_tail) and "NO_INSTALL" not in constraints:
            constraints.append("NO_INSTALL")
        if re.search(r"\b(?:download\w*|pull\w*)\b", w_tail) and "NO_DOWNLOAD" not in constraints:
            constraints.append("NO_DOWNLOAD")
        if re.search(r"\b(?:modif\w*|edit\w*|writ\w*|chang\w*)\b", w_tail) and "NO_MODIFY_FILES" not in constraints:
            constraints.append("NO_MODIFY_FILES")
        if re.search(r"\b(?:delet\w*|remov\w*|eras\w*|wip\w*)\b", w_tail) and "NO_DELETE" not in constraints:
            constraints.append("NO_DELETE")
    cleaned_for_obj = re.sub(r"\s*,?\s*\bbut\b\s*$", "", cleaned_for_obj, flags=re.IGNORECASE).strip(" ,;.")

    cond_match = _CONDITIONAL_RE.match(cleaned_for_obj or text)
    is_conditional = bool(cond_match)
    dependencies: list[dict[str, Any]] = []
    secondary_objectives: list[str] = []

    if cond_match:
        cond_expr = cond_match.group(1).strip()
        then_act = cond_match.group(2).strip()
        else_act = cond_match.group(3).strip() if cond_match.group(3) else None
        primary_objective = then_act
        dependencies.append({
            "type": "conditional",
            "condition": cond_expr,
            "then": then_act,
            "else": else_act,
        })
        if else_act:
            secondary_objectives.append(else_act)
    else:
        clauses = [
            c.strip(" ,;")
            for c in re.split(r"\b(?:and\s+then|after\s+that|then)\b|;", cleaned_for_obj or text, flags=re.IGNORECASE)
            if c.strip(" ,;")
        ]
        if len(clauses) == 1 and ", and " in (cleaned_for_obj or text).lower():
            clauses = [c.strip(" ,;") for c in re.split(r",\s*and\s+", cleaned_for_obj or text, flags=re.IGNORECASE) if c.strip(" ,;")]
        primary_objective = clauses[0] if clauses else text
        secondary_objectives = clauses[1:]
        for idx in range(1, len(clauses)):
            dependencies.append({
                "type": "sequential",
                "step_index": idx + 1,
                "depends_on_step": idx,
                "action": clauses[idx],
            })

    referenced_files = list(dict.fromkeys(_FILE_TOKEN_RE.findall(text)))
    referenced_projects: list[str] = []
    for m in re.finditer(r"(?:[a-zA-Z]:[\\/][^\s,;\"']+|/(?:home|Users|var|tmp|opt)/[^\s,;\"']+)", text):
        candidate = m.group(0)
        if candidate not in referenced_files:
            referenced_projects.append(candidate)
    if re.search(r"\b(?:current|this|my)\s+project\b", lower) and "current_project" not in referenced_projects:
        referenced_projects.append("current_project")
    if re.search(r"\bother\s+(?:project|folder|repo(?:sitory)?)\b", lower) and "other_project" not in referenced_projects:
        referenced_projects.append("other_project")

    entities: list[str] = list(referenced_files)
    for app_m in re.finditer(r"\b(vscode|vs\s*code|chrome|notepad|calculator|powershell|terminal|git|pytest)\b", lower):
        ent = app_m.group(1)
        if ent not in entities:
            entities.append(ent)

    op_map = [
        ("delete", r"\b(?:delete|remove|erase|wipe|purge|clean\s+junk)\b"),
        ("fix", r"\b(?:fix|patch|repair|resolve|apply)\b"),
        ("summarize", r"\b(?:summarize|summarise|summary|tldr)\b"),
        ("inspect", r"\b(?:inspect|check|analyze|analyse|audit|review|read|show|logs?)\b"),
        ("run", r"\b(?:run|execute|pytest|build|test)\b"),
        ("open", r"\b(?:open|launch|start)\b"),
        ("close", r"\b(?:close|quit|exit|kill|stop)\b"),
        ("plan", r"\b(?:plan|prepare|decompose|schedule)\b"),
        ("search", r"\b(?:search|find|research|lookup|google)\b"),
        ("explain", r"\b(?:explain|what\s+is|how\s+to|why|describe)\b"),
    ]
    requested_operation = "chat"
    for op_name, pat_s in op_map:
        if re.search(pat_s, lower):
            requested_operation = op_name
            break
    if is_discussion and requested_operation in ("delete", "run", "open", "close", "fix"):
        requested_operation = "explain"

    ambiguity: Optional[str] = None
    if re.match(r"^(?:please\s+)?(?:do\s+(?:it|that|this|the\s+same\s+thing)|fix\s+it|open\s+it|undo\s+that)\b", lower):
        ambiguity = "Pronoun or underspecified target requires contextual resolution."
    elif "other project" in lower or "other folder" in lower:
        ambiguity = "Target 'other project/folder' requires unambiguous project context."

    if is_discussion or requested_operation in ("explain", "summarize", "inspect", "search", "plan", "chat"):
        risk_classification = "READ_ONLY" if requested_operation in ("explain", "summarize", "inspect", "search", "plan") else "LOW_RISK"
    elif requested_operation == "delete" or any(w in lower for w in ("reset --hard", "rm -rf", "purge")):
        risk_classification = "DESTRUCTIVE"
    elif requested_operation in ("fix", "run", "open", "close") or any(w in lower for w in ("write", "modify", "edit", "commit", "install")):
        risk_classification = "STATE_CHANGING"
    else:
        risk_classification = "LOW_RISK"

    capabilities: list[str] = []
    if intent_result is not None:
        capabilities.append(intent_result.intent.value)
    if referenced_files or requested_operation in ("summarize", "inspect"):
        capabilities.append("file_analysis")
    if requested_operation in ("run", "fix") or "test" in lower or "log" in lower:
        capabilities.append("diagnostics")
    if is_conditional or len(secondary_objectives) > 0:
        capabilities.append("workflow_orchestration")

    expected_outcome = (
        f"Explain/discuss safely without executing ({primary_objective})"
        if is_discussion
        else f"Complete '{primary_objective}'" + (f" obeying constraints {constraints}" if constraints else "")
    )

    return StructuredIntent(
        primary_objective=primary_objective,
        secondary_objectives=secondary_objectives,
        entities=entities,
        referenced_files=referenced_files,
        referenced_projects=referenced_projects,
        requested_operation=requested_operation,
        constraints=constraints,
        dependencies=dependencies,
        required_capabilities=list(dict.fromkeys(capabilities)),
        ambiguity=ambiguity,
        risk_classification=risk_classification,
        expected_outcome=expected_outcome,
        is_discussion_only=is_discussion,
        is_conditional=is_conditional,
        is_correction=is_correction,
    )


def _is_action_explanation_request(text: str) -> bool:
    """True when user is asking how to do an action, or explicitly instructing NOT to execute an action."""
    clean = text.strip().lower()
    if _ACTION_EXPLANATION_PAT.search(clean):
        return True
    if re.search(r"\b(?:don't|do\s+not|never)\s+(?:open|launch|run|close|execute|delete)\b.*?\b(?:just\s+tell|explain|how\s+to|just\s+show)\b", clean):
        return True
    if re.search(r"\b(?:what\s+does|explain\s+what)\b.*\b(?:do|mean)\b", clean):
        return True
    return False


def _is_polite_action_request(text: str) -> tuple[bool, str]:
    """Check if query is a polite request to perform an action (e.g. 'Can you open VS Code?')."""
    clean = text.strip()
    match = _POLITE_ACTION_PREFIX_RE.match(clean)
    if match:
        remainder = clean[match.end():].strip()
        tokens = remainder.split()
        if tokens:
            first_word = tokens[0].lower()
            if first_word in _ACTION_VERBS:
                return True, remainder
    return False, clean


def _extract_action_and_restrictions(text: str) -> tuple[str, list[str]]:
    """Extract trailing restrictions such as 'but don't run any commands'."""
    rest_match = re.search(
        r"\b(?:but|and)\s+(?:(?:please\s+)?(?:don't|do\s+not|never|without))\s+(.+)$",
        text,
        re.IGNORECASE,
    )
    if rest_match:
        restriction = "don't " + rest_match.group(1).strip()
        clean_action = text[:rest_match.start()].strip(" ,;.")
        return clean_action, [restriction]
    return text, []

_SYS_NOUNS = re.compile(r"\b(?:ram|cpu|disk|memory|gpu|vram|battery)\b", re.IGNORECASE)
_SYS_ANCHORS = re.compile(
    r"\b(?:my|this\s+pc|this\s+computer|this\s+machine|current|free|available|usage|load|temp|temperature|stats|vitals|specs?|status)\b",
    re.IGNORECASE,
)


def _is_host_system_monitor_query(text: str) -> bool:
    """True only when inquiry is host-scoped hardware metrics, not general CS theory."""
    return bool(_SYS_NOUNS.search(text)) and bool(_SYS_ANCHORS.search(text))


STOP_COMMANDS = frozenset((
    "stop", "stop it", "stop that", "stop now", "stop speaking", "stop talking", "stop playback",
    "jarvis stop", "i will stop", "please stop",
    "cancel", "cancel that", "cancel it", "cancel now",
    "halt", "pause", "never mind", "nevermind",
    "stand down", "shut up", "be quiet", "abort", "dismissed"
))


def is_stop_command(text: Optional[str]) -> bool:
    """Check if an utterance is an immediate emergency stop or cancellation request."""
    if not text:
        return False
    t_clean = text.lower().rstrip(".!? ").strip()
    # Explicitly avoid treating questions discussing stopping as cancellation commands
    if t_clean.startswith(("why ", "how ", "what ", "when ", "who ", "where ", "did you stop", "have you stopped")):
        return False
    t_cmd = re.sub(r'^(?:(?:hey|hi|hello|ok)\s+)?jarvis[,:\s]*', '', t_clean).strip()
    if t_cmd in STOP_COMMANDS:
        return True
    if t_cmd.startswith(("stop ", "cancel ", "halt ", "abort ")):
        if t_cmd.startswith("stop by "):
            return False
        return True
    return False


def _fallback_result(reason: str) -> IntentResult:
    logger.warning(f"[intent] Falling back to GENERAL_CHAT: {reason}")
    return IntentResult(
        intent=Intent.GENERAL_CHAT,
        confidence=0.0,
        requires_tools=False,
        requires_confirmation=False,
    )


def _fast_deterministic_classify(message: str) -> Optional[IntentResult]:
    """
    High-confidence deterministic pre-router (Section 7 & Performance Optimization).
    Instantly classifies unambiguous, high-frequency patterns (<1ms) without
    invoking a multi-second LLM JSON-schema evaluation:
      - Everyday greetings, presence checks, hearing tests
      - Basic arithmetic (e.g. 5 plus 7)
      - Jokes, humor, singing, capabilities
      - Immediate emergency stop / cancellation
      - Unambiguous application launches ("open Chrome", "launch Notepad")
      - Direct security / storage maintenance ("scan system", "clean junk")
    Returns None if the intent is complex, ambiguous, or needs deep semantic classification.
    """
    m = message.strip()
    if not m:
        return _fallback_result("empty message")

    lower = m.lower()
    # Strip leading vocatives like "jarvis, " or "hey jarvis, "
    clean = re.sub(r"^(?:(?:hey|hi|hello|ok)\s+)?jarvis[,:\s]*", "", lower).strip()
    clean = re.sub(r"[,.?!]+$", "", clean).strip()

    # If message was purely vocative/greeting like "JARVIS" or "Hey JARVIS" or "Hello JARVIS"
    if not clean or clean in ("hey", "hi", "hello", "good morning", "good afternoon", "good evening", "good night"):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "mode": None},
        )

    # 1. Immediate Emergency Stop / Cancellation
    if is_stop_command(clean):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "mode": None},
        )

    # 1B. Time & Date (<1ms Deterministic Fast Path)
    if clean.startswith(("what time", "what is the time", "what's the time", "tell me the time", "current time", "what date", "what day")) or clean in (
        "time now", "what day is it", "what is today's date",
        "what's today's date", "what is the date", "what date is it", "today's date", "today date"
    ):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "fast_type": "time_query"},
        )

    # 2. Greetings, Hearing Checks, Small Talk
    if clean in (
        "hi", "hello", "hey", "good morning", "good afternoon", "good evening", "good night",
        "can you hear me", "can you hear me now", "are you there", "are you online",
        "wake up", "testing", "test", "how are you", "how are you doing", "how do you feel",
        "how are you today", "how are things", "how's it going", "hows it going"
    ) or clean.startswith(("can you hear me", "are you there", "can you help me", "how are you", "how do you", "hello", "hi ", "hey ")):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "mode": None},
        )

    # 3. Simple Arithmetic (e.g. "what is 25 * 4", "calculate 128 / 8", "15 + 27", "25 x 4", "10 ÷ 2", "2 to the power of 8")
    math_ops = r'(?:plus|minus|times|multiplied\s+by|divided\s+by|to\s+the\s+power\s+of|\+|\-|\*|\/|x|×|÷|\^)'
    if re.search(rf'^(?:what\s+is\s+|what\'s\s+|calculate\s+|how\s+much\s+is\s+)?-?\d+(?:\.\d+)?\s*{math_ops}\s*-?\d+(?:\.\d+)?', clean):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "fast_type": "arithmetic", "execution_path": "FAST"},
        )

    # 3A-2. DSA Static Knowledge Fast Path (<1ms)
    if any(k in clean for k in ("compare bfs and dfs", "compare dfs and bfs")) or clean.startswith("dsa "):
        return IntentResult(
            intent=Intent.DSA,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.DSA.value, "confidence": 1.0, "fast_type": "dsa_fast"},
        )

    # 3B. Action vs Explanation Distinction (Phase 2 Requirement)
    # Queries asking HOW to do something ("How do I open VS Code?", "How can I launch Chrome?"),
    # or instructing NOT to execute an action ("Don't open VS Code; just tell me how to launch it", "Do not open VS Code")
    # MUST resolve to GENERAL_CHAT / explanation and NEVER execute tools or APP_LAUNCH.
    if _is_action_explanation_request(clean):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={
                "intent": Intent.GENERAL_CHAT.value,
                "confidence": 1.0,
                "fast_type": "action_explanation",
                "execution_path": "FAST",
            },
        )

    # Extract any trailing negative constraints / restrictions ("but don't run any commands")
    clean_action, extracted_restrictions = _extract_action_and_restrictions(clean)
    is_polite, action_remainder = _is_polite_action_request(clean_action)
    effective_action = action_remainder if is_polite else clean_action

    # 3B. File / Document Analysis or Inspection Fast Path (<1ms)
    # Requests that summarize, explain, review, read, or inspect an uploaded file, document,
    # pdf, docx, attachment, or explicit file path MUST route to FILE_OPERATION (document pipeline)
    # rather than being swallowed by the conceptual question / pure question fast path.
    _FILE_DOCUMENT_ACTION_PAT = re.compile(
        r"\b(?:analy[sz]e|inspect|review|summarize|summarise|read|check|examine|overview|break\s+down|walk\s+through|give\s+me\s+(?:a\s+)?summary\s+of|summary\s+of)\s+(?:this\s+|the\s+|my\s+|an?\s+)?(?:uploaded\s+|attached\s+)?(?:file|document|pdf|docx?|txt|csv|spreadsheet|code\s+file|text\s+file|attachment|paper|report)\b"
        r"|\b(?:summarize|summarise|explain|review|analy[sz]e|give\s+me\s+(?:a\s+)?summary\s+of)\s+(?:this|the|attached|uploaded|my|an?)\s+(?:document|pdf|docx?|file|attachment|paper|report)\b"
        r"|\b(?:summarize|summarise|explain|review|analy[sz]e|read)\s+(?:the\s+file\s+|file\s+|document\s+)?(?:[a-zA-Z]:[/\\]|\.{1,2}[/\\]|[/\\])?[\w./\\-]+\.(?:pdf|docx?|txt|csv|xlsx?|md|json|log)\b"
        r"|\b(?:summarize|summarise|explain|review|analy[sz]e|give\s+me\s+(?:a\s+)?summary\s+of)\s+(?:this\s+|the\s+)?(?:uploaded\s+|attached\s+)?file\b"
        r"|\b(?:uploaded|attached)\s+(?:file|document|pdf|docx?|attachment|spreadsheet)\b",
        re.IGNORECASE,
    )
    if _FILE_DOCUMENT_ACTION_PAT.search(clean):
        return IntentResult(
            intent=Intent.FILE_OPERATION,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.FILE_OPERATION.value, "confidence": 1.0, "fast_type": "file_analysis_regex"},
        )

    # 3C. Pure Question Fast Path (Inverted Detection Order: evaluated BEFORE action/system triggers)
    # Questions seeking knowledge, explanations, conceptual comparisons, or definitions
    # deterministically route to GENERAL_CHAT (<1ms) without LLM classification stalls.
    _NOT_PURE_QUESTION = re.compile(
        r"\b(?:failing|broken|bug|traceback|error in|\.py|\.js|\.cpp|\.ts|\.java|\.pdf|\.txt|\.docx|\.csv|\.md)\b"
        r"|\b(?:code|function|snippet|method|class|implementation|def\s+|return\s+)\b"
        r"|\b(?:uploaded|attached|attachment|document|pdf|docx|spreadsheet)\b"
        r"|\b(?:this\s+file|the\s+file|that\s+file|my\s+file|this\s+pdf|the\s+pdf|this\s+document|the\s+document)\b"
        r"|\b(?:interview|beginner|technical|line\s+by\s+line|exam|eli5)\s+mode\b"
        r"|\b(?:quiz me|exam prep|flashcard|study session|teach me)\b"
        r"|\b(?:git\s+status|git\s+diff|git\s+log|git\s+branch|git\s+commit|screen|screenshot)\b",
        re.IGNORECASE,
    )

    from app.tools import code_analysis
    has_inline_code, _, _ = code_analysis.extract_inline_code(clean)
    if has_inline_code:
        if clean.startswith(("explain", "walk me through", "clarify", "how does this work", "how does this code")):
            return IntentResult(
                intent=Intent.CODE_EXPLANATION,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=False,
                raw={"intent": Intent.CODE_EXPLANATION.value, "confidence": 1.0, "fast_type": "inline_code_explain"},
            )
        if any(clean.startswith(w) for w in ("review", "analyze", "check", "inspect", "audit", "lint", "refactor", "optimize", "suggest refactor", "find bug", "security")):
            return IntentResult(
                intent=Intent.CODE_ANALYSIS,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=False,
                raw={"intent": Intent.CODE_ANALYSIS.value, "confidence": 1.0, "fast_type": "inline_code_analysis"},
            )
    is_pure_question = any(
        clean == starter or clean.startswith(starter + " ")
        for starter in _QUESTION_STARTERS
    )
    if is_pure_question and not is_polite:
        if not _is_host_system_monitor_query(clean) and not _NOT_PURE_QUESTION.search(clean):
            return IntentResult(
                intent=Intent.GENERAL_CHAT,
                confidence=0.95,
                requires_tools=False,
                requires_confirmation=False,
                raw={
                    "intent": Intent.GENERAL_CHAT.value,
                    "confidence": 0.95,
                    "fast_type": "pure_question",
                    "execution_path": "FAST",
                },
            )

    # 3D. Host-Scoped System Hardware Monitor & Status
    # Strictly distinguishes host metrics ("how much ram is free?", "my cpu usage") from concepts ("what is virtual memory?")
    if _is_host_system_monitor_query(clean):
        return IntentResult(
            intent=Intent.SYSTEM_MONITOR,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.SYSTEM_MONITOR.value, "confidence": 1.0, "fast_type": "system_monitor_host"},
        )

    # Check Ollama process/service running ("Check whether Ollama is running")
    if re.search(r"\b(?:check|is|see)\s+(?:whether\s+|if\s+)?ollama\s+(?:is\s+)?(?:running|online|active|up)\b", clean):
        return IntentResult(
            intent=Intent.SYSTEM_MONITOR,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.SYSTEM_MONITOR.value, "confidence": 1.0, "fast_type": "check_ollama"},
        )

    # 4. Capabilities & Identity
    if clean in (
        "what can you do", "what can you do for me", "who are you", "what are you",
        "what are your capabilities", "introduce yourself", "help", "help me"
    ):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "mode": None},
        )

    # 5. Jokes, Humor, Singing
    if clean in (
        "tell me a joke", "tell a joke", "make me laugh", "say something funny",
        "can you cheer me up", "cheer me up", "can you sing", "can you sing for me",
        "sing a song", "sing for me", "sing me a song", "sing something"
    ):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "mode": None},
        )

    # 5B. Study, Quiz, Exam Prep & Guided Learning (<1ms Fast Path)
    if "study session" in clean or clean.startswith(("study ", "quiz me", "quiz on", "exam prep", "start a study session", "start study session", "teach me")) or "flashcard" in clean:
        return IntentResult(
            intent=Intent.STUDY,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.STUDY.value, "confidence": 1.0, "fast_type": "study_workflow"},
        )

    # 5C. Hackathon Assistant Fast Path (<1ms)
    if any(k in clean for k in ("hackathon idea", "hackathon ideas", "hackathon project idea", "hackathon project ideas", "hackathon proposal", "hackathon project")):
        return IntentResult(
            intent=Intent.HACKATHON,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.HACKATHON.value, "confidence": 1.0, "fast_type": "hackathon_fast"},
        )

    # 6. Ambiguous / Missing Target Command Detection (Section 3 Requirement)
    vague_targets = {"it", "this", "that", "something", "the app", "the application", "an app", "a program", "program", "app"}
    trusted_apps = {"chrome", "google chrome", "notepad", "calculator", "calc", "explorer", "file explorer", "vs code", "vscode", "visual studio code"}

    # Terms that describe non-app concepts (workflows, study, files, system operations)
    _NON_APP_WORDS = {
        "file", "project", "folder", "directory", ".py", ".js", ".html", ".txt", ".json", ".md",
        ".com", ".org", ".net", "http", "https",
        "study", "session", "quiz", "exam", "prep", "test", "tests",
        "benchmark", "timer", "workflow", "debug", "debugging", "coding", "conversation",
        "interview", "review", "meeting", "recording", "call", "stream", "music", "video",
        "song", "task", "job", "lesson", "question", "prompt"
    }

    if clean in ("open", "launch", "start", "run") or (clean.startswith(("open ", "launch ", "start ", "run ")) and clean.split(maxsplit=1)[1] in vague_targets):
        return IntentResult(
            intent=Intent.APP_LAUNCH,
            confidence=0.4,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.APP_LAUNCH.value, "confidence": 0.4, "missing_target": True, "action": "open"},
        )

    if clean in ("close", "quit", "exit") or (clean.startswith(("close ", "quit ", "exit ")) and clean.split(maxsplit=1)[1] in vague_targets):
        return IntentResult(
            intent=Intent.APP_CLOSE,
            confidence=0.4,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.APP_CLOSE.value, "confidence": 0.4, "missing_target": True, "action": "close"},
        )

    # 6B. Terminal & Command Prompt Fast Path (<1ms)
    _COMMON_CLI = {"dir", "ls", "pwd", "pip list", "pip freeze", "pytest", "whoami", "ipconfig", "ifconfig"}
    if (
        re.search(r"\b(?:use|open|run|access|bring\s+up|launch)\s+(?:the\s+)?terminal\b", effective_action)
        or effective_action.startswith(("terminal ", "cmd ", "powershell ", "bash ", "run `", "execute `", "pip ", "python ", "npm ", "npx ", "node ", "pytest "))
        or (
            effective_action.startswith(("cat ", "type ", "rm ", "del ", "grep ", "head ", "tail ", "mkdir ", "touch "))
            and not (effective_action.startswith("cat ") and any(effective_action.startswith(f"cat {w}") for w in ("is ", "are ", "was ", "were ", "can ", "food ", "lover ")))
            and not (effective_action.startswith("type ") and any(effective_action.startswith(f"type {w}") for w in ("of ", "is ", "are ")))
        )
        or effective_action in ("terminal", "command prompt", "powershell", "bash")
        or effective_action in _COMMON_CLI
    ):
        return IntentResult(
            intent=Intent.TERMINAL,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=True,
            raw={"intent": Intent.TERMINAL.value, "confidence": 1.0, "fast_type": "terminal_fast"},
        )

    # 6C. Workstation Prep Intent ("I want to work on my Python project")
    if re.search(r"\b(?:i\s+want\s+to|i\s+need\s+to|let's|lets)\s+work\s+on\s+(?:my\s+|the\s+)?(?:[a-zA-Z0-9_-]+\s+)?project\b", effective_action):
        return IntentResult(
            intent=Intent.APP_LAUNCH,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=True,
            raw={
                "intent": Intent.APP_LAUNCH.value,
                "confidence": 1.0,
                "app_name": "vs code",
                "trusted": True,
                "fast_type": "workstation_prep",
                "restrictions": extracted_restrictions,
            },
        )

    # 6D. Open Project Folder Intent ("Open a project folder", "I need to open my project folder")
    if re.search(r"\b(?:open|bring\s+up|explore|show)\s+(?:a\s+|the\s+|my\s+)?(?:project\s+)?(?:folder|directory)\b", effective_action):
        return IntentResult(
            intent=Intent.FILE_OPERATION,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.FILE_OPERATION.value, "confidence": 1.0, "fast_type": "open_project_folder"},
        )

    # 6E. List Files / Directory Contents ("list files", "list directory", "show files")
    if re.search(r"\b(?:list|show|view)\s+(?:the\s+|all\s+)?(?:files|directory|folder\s+contents)\b", effective_action):
        return IntentResult(
            intent=Intent.FILE_OPERATION,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.FILE_OPERATION.value, "confidence": 1.0, "fast_type": "list_files"},
        )

    # Explicit terminal command execution ("run command <x>", "run the command <x>", "execute command <x>")
    cmd_lead = re.match(r"^(?:please\s+)?(?:can you\s+|could you\s+)?(?:run|execute)\s+(?:(?:the|a)\s+)?(?:terminal\s+)?command\s+(.+)$", effective_action, re.IGNORECASE)
    if cmd_lead:
        return IntentResult(
            intent=Intent.TERMINAL,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=True,
            raw={"intent": Intent.TERMINAL.value, "confidence": 1.0, "command": cmd_lead.group(1).strip(), "fast_type": "explicit_command"},
        )

    # 7. Unambiguous App Launch ("open chrome", "launch notepad", "start calculator", "can you open calculator for me", "open calculator app")
    # Only if NOT a file path (which belongs to FILE_OPERATION) or URL/website/workflow/study task
    app_pat = re.compile(
        r"^(?:please\s+)?(?:can you\s+|could you\s+|would you\s+)?"
        r"(?:please\s+)?(?:open|launch|start|run|fire up|bring up)\s+"
        r"(?:up\s+)?(?:the\s+|my\s+|an?\s+)?(.+?)"
        r"(?:\s+(?:app|application|program))?"
        r"(?:\s+(?:for me|please|now|thanks|thank you))?$",
        re.IGNORECASE,
    )
    app_match = app_pat.match(effective_action)
    if app_match:
        target = app_match.group(1).strip()
        target_lower = target.lower()
        target_lower = re.sub(r"^(?:the|my|an|a)\s+", "", target_lower).strip()
        target_lower = re.sub(r"\s+(?:app|application|program)$", "", target_lower).strip()
        target_tokens = set(re.findall(r'[a-zA-Z0-9]+', target_lower))
        is_trusted = target_lower in trusted_apps
        is_terminal_like = (
            target.startswith("`")
            or target.endswith("`")
            or target_lower in _COMMON_CLI
            or target_lower.startswith(("`", "pip ", "python ", "npm ", "node ", "git ", "pytest ", "ls ", "dir ", "echo ", "cat ", "curl ", "command ", "the command "))
            or " --" in target_lower
            or " -" in target_lower
            or any(tok in target_tokens for tok in ("pip", "npm", "pytest", "python", "curl", "docker", "powershell", "cmd", "command"))
        )
        if is_terminal_like or target.startswith("`") or effective_action.startswith("run `") or "`" in effective_action:
            return IntentResult(
                intent=Intent.TERMINAL,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=True,
                raw={"intent": Intent.TERMINAL.value, "confidence": 1.0, "fast_type": "terminal_fast"},
            )
        if (
            target_lower not in vague_targets
            and not is_terminal_like
            and not (target_tokens & _NON_APP_WORDS)
            and not any(k in target_lower for k in ("file", "project", "folder", "directory", ".py", ".js", ".html", ".txt", ".json", ".md", ".com", ".org", ".net", "http"))
            and (is_trusted or len(target_lower.split()) <= 3)
        ):
            return IntentResult(
                intent=Intent.APP_LAUNCH,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=True,
                raw={
                    "intent": Intent.APP_LAUNCH.value,
                    "confidence": 1.0,
                    "mode": None,
                    "trusted": is_trusted,
                    "app_name": target_lower,
                    "fast_type": "app_launch_regex",
                    "restrictions": extracted_restrictions,
                },
            )

    # 8. Unambiguous App Close ("close chrome", "quit notepad", "exit calculator", "can you close the calculator app")
    close_pat = re.compile(
        r"^(?:please\s+)?(?:can you\s+|could you\s+|would you\s+)?"
        r"(?:please\s+)?(?:close|quit|exit|shut down|terminate|kill)\s+"
        r"(?:down\s+)?(?:the\s+|my\s+|an?\s+)?(.+?)"
        r"(?:\s+(?:app|application|program))?"
        r"(?:\s+(?:for me|please|now|thanks|thank you))?$",
        re.IGNORECASE,
    )
    close_match = close_pat.match(effective_action)
    if close_match:
        target = close_match.group(1).strip()
        target_lower = target.lower()
        target_lower = re.sub(r"^(?:the|my|an|a)\s+", "", target_lower).strip()
        target_lower = re.sub(r"\s+(?:app|application|program)$", "", target_lower).strip()
        target_tokens = set(re.findall(r'[a-zA-Z0-9]+', target_lower))
        is_trusted = target_lower in trusted_apps
        if (
            target_lower not in vague_targets
            and not (target_tokens & _NON_APP_WORDS)
            and not any(k in target_lower for k in ("file", "project", "folder", "directory", ".py", ".js", ".html", ".txt", ".json", ".md"))
            and (is_trusted or len(target_lower.split()) <= 3)
        ):
            return IntentResult(
                intent=Intent.APP_CLOSE,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=False,
                raw={"intent": Intent.APP_CLOSE.value, "confidence": 1.0, "mode": None, "trusted": is_trusted, "app_name": target_lower, "fast_type": "app_close_regex"},
            )

    # 9. Explicit Live Web Search & Weather
    search_match = re.match(r'^(?:find(?:\s+online|\s+the\s+web|\s+official)?\s+|search(?:\s+the\s+web|\s+online|\s+google)?\s+(?:for\s+)?|google\s+|browse\s+for\s+|look\s+up\s+)(.+)$', clean)
    if search_match:
        query = search_match.group(1).strip()
        if query and query.lower() not in vague_targets and not any(k in query.lower() for k in ("bug", "bugs", "error", "errors")):
            return IntentResult(
                intent=Intent.WEB_SEARCH,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=False,
                raw={"intent": Intent.WEB_SEARCH.value, "confidence": 1.0, "query": query, "fast_type": "web_search_fast"},
            )

    # 9B. Evidence-based Research Mode (<1ms Fast Path)
    research_match = re.match(
        r'^(?:research|investigate|deep\s+dive\s+into|do\s+research\s+on|run\s+research\s+on|compare\s+these\s+two)\s+(.+)$'
        r'|^(?:conduct|run|do)\s+(?:a\s+)?(?:comparative\s+)?research\s+(?:on|comparing)\s+(.+)$',
        clean,
        re.IGNORECASE,
    )
    if research_match:
        topic = (research_match.group(1) or research_match.group(2) or "").strip()
        if topic and topic.lower() not in vague_targets:
            return IntentResult(
                intent=Intent.RESEARCH,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=False,
                raw={"intent": Intent.RESEARCH.value, "confidence": 1.0, "topic": topic, "fast_type": "research_fast"},
            )

    # 10. System Maintenance (Security & Storage)
    if clean in ("scan system", "system scan", "scan for threats", "check for malware", "run security scan") or (
        ("scan" in clean or "check" in clean) and any(k in clean for k in ("threats", "malware", "viruses", "security scan", "security threats"))
    ):
        return IntentResult(
            intent=Intent.SYSTEM_SECURITY,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.SYSTEM_SECURITY.value, "confidence": 1.0, "mode": None},
        )

    if clean in ("clean junk", "clean storage", "clean temporary files", "clean temp files", "free disk space", "clean junk files"):
        return IntentResult(
            intent=Intent.SYSTEM_STORAGE,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.SYSTEM_STORAGE.value, "confidence": 1.0, "mode": None},
        )

    # 10B. System Monitor & Workstation Vitals (<1ms Fast Path)
    sys_mon_pat = re.compile(
        r"(?:check|show|view|display|what(?:'s|\s+is)|how\s+is|monitor|inspect)\s*(?:my\s+|the\s+)?(?:laptop\s+|pc\s+|computer\s+|system\s+)?(?:cpu|ram|gpu|memory|vram|hardware|vitals|performance|system\s+load|workstation\s+load|resources?|specs?|health|status)"
        r"|how\s+(?:hard|much)\s+(?:is\s+)?(?:my\s+)?(?:computer|laptop|pc|system|cpu|gpu|machine)\s+(?:working|running|loaded|busy)"
        r"|how\s+much\s+(?:ram|memory|cpu|vram)\s+(?:am\s+i\s+using|is\s+being\s+used|is\s+free|is\s+used)"
        r"|is\s+(?:my\s+)?(?:gpu|cpu|laptop|computer|system)\s+under\s+heavy\s+load"
        r"|\b(?:cpu\s+usage|ram\s+usage|memory\s+usage|gpu\s+usage|system\s+vitals|hardware\s+vitals|system\s+status|laptop\s+performance|pc\s+performance)\b",
        re.IGNORECASE,
    )
    if sys_mon_pat.search(clean):
        return IntentResult(
            intent=Intent.SYSTEM_MONITOR,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.SYSTEM_MONITOR.value, "confidence": 1.0, "fast_type": "system_monitor_regex"},
        )

    # 10C. File & Document Analysis (<1ms Fast Path)
    file_pat = re.compile(
        r"\b(?:analy[sz]e|inspect|review|summarize|summarise|read|check|examine)\s+(?:this\s+|the\s+)?(?:uploaded\s+|attached\s+)?(?:file|document|pdf|docx|spreadsheet|code\s+file|text\s+file)\b"
        r"|\b(?:summarize|summarise)\s+(?:this|the|attached|uploaded)\s+(?:document|pdf|docx|file)\b",
        re.IGNORECASE,
    )
    if file_pat.search(clean):
        return IntentResult(
            intent=Intent.FILE_OPERATION,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.FILE_OPERATION.value, "confidence": 1.0, "fast_type": "file_analysis_regex"},
        )

    # 10D. Code Analysis & Explanation (<1ms Fast Path)
    code_analysis_pat = re.compile(
        r"\b(?:analy[sz]e|review|check|inspect|lint|audit|refactor|optimize)\s+(?:this\s+|the\s+|my\s+|a\s+)?(?:python\s+|javascript\s+|c\+\+\s+)?(?:code|function|method|class|snippet|implementation)(?:\s+for\s+(?:bugs|errors|issues|vulnerabilities|performance))?\b"
        r"|\b(?:analy[sz]e|review|check|inspect|lint|audit)\s+(?:the\s+file\s+|file\s+)?[\w./\\-]+\.(?:py|js|ts|tsx|jsx|c|cpp|h|java|go|rs|dart)\b"
        r"|\b(?:security\s+review|performance\s+analysis|refactoring\s+suggestions?)\b"
        r"|\bfind\s+(?:the\s+)?(?:bugs|errors|problems|issues)\s+in\s+(?:this\s+|my\s+|the\s+)?code\b",
        re.IGNORECASE,
    )
    if code_analysis_pat.search(clean):
        return IntentResult(
            intent=Intent.CODE_ANALYSIS,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.CODE_ANALYSIS.value, "confidence": 1.0, "fast_type": "code_analysis_regex"},
        )

    exp_mode_match = re.search(r"\b(interview|beginner|technical|line_by_line|line\s+by\s+line|exam|eli5)\s+mode\b", clean, re.IGNORECASE)
    code_explain_pat = re.compile(
        r"\b(?:explain|walk\s+me\s+through|clarify|how\s+does\s+this\s+work)\s+(?:this\s+|the\s+)?(?:code|function|class|method|snippet|implementation)\b",
        re.IGNORECASE,
    )
    if exp_mode_match or code_explain_pat.search(clean):
        detected_mode = None
        if exp_mode_match:
            detected_mode = exp_mode_match.group(1).upper().replace(" ", "_")
        return IntentResult(
            intent=Intent.CODE_EXPLANATION,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.CODE_EXPLANATION.value, "confidence": 1.0, "mode": detected_mode},
            mode=detected_mode,
        )

    # 10E. Project Analysis (<1ms Fast Path)
    project_pat = re.compile(
        r"\b(?:analy[sz]e|inspect|review|scan|show|display)\s+(?:the\s+|my\s+|this\s+)?(?:project(?:\s+structure|\s+files)?|directory\s+structure|repository|repo|codebase)\b"
        r"|\bproject\s+(?:review|summary|structure|overview)\b",
        re.IGNORECASE,
    )
    if project_pat.search(clean):
        return IntentResult(
            intent=Intent.PROJECT_ANALYSIS,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.PROJECT_ANALYSIS.value, "confidence": 1.0, "fast_type": "project_analysis_regex"},
        )

    # 10F. Git Operations (<1ms Fast Path)
    git_pat = re.compile(
        r"^(?:show\s+|check\s+|run\s+|get\s+)?git\s+(?:status|diff|log|branch|branches|commits?|remote|checkout|reset|clean|push|pull|fetch|add)\b"
        r"|^git\s+"
        r"|\b(?:show|check)\s+(?:uncommitted\s+changes|git\s+status|git\s+diff|git\s+log|git\s+branches?)\b",
        re.IGNORECASE,
    )
    if git_pat.search(clean):
        return IntentResult(
            intent=Intent.GIT,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=False,
            raw={"intent": Intent.GIT.value, "confidence": 1.0, "fast_type": "git_regex"},
        )

    # 10G. Developer Mode & Debugging (<1ms Fast Path)
    dev_pat = re.compile(
        r"\b(?:enter|start|activate|switch\s+to)\s+developer\s+mode\b"
        r"|\b(?:my\s+code\s+isn't\s+working|code\s+not\s+working|help\s+me\s+debug|why\s+is\s+.*?\s+failing|debug\s+this|explain\s+the\s+error|explain\s+this\s+error|what\s+does\s+this\s+error\s+mean|debug\s+this\s+error|start\s+debugging|why\s+is\s+.*?\s+broken)\b",
        re.IGNORECASE,
    )
    if dev_pat.search(clean):
        return IntentResult(
            intent=Intent.DEBUG if "failing" in clean or "broken" in clean else Intent.DEVELOPER_MODE,
            confidence=1.0,
            requires_tools=True if ("failing" in clean or "broken" in clean) else False,
            requires_confirmation=False,
            raw={"intent": (Intent.DEBUG if "failing" in clean or "broken" in clean else Intent.DEVELOPER_MODE).value, "confidence": 1.0, "fast_type": "developer_mode_regex"},
        )

    # 10G-2. DSA Fast Path (<1ms)
    if any(k in clean for k in ("compare bfs and dfs", "compare dfs and bfs")) or clean.startswith("dsa "):
        return IntentResult(
            intent=Intent.DSA,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.DSA.value, "confidence": 1.0, "fast_type": "dsa_fast"},
        )

    # 10G-3. Planning Fast Path (<1ms)
    if any(k in clean for k in ("make me a plan", "create a plan", "prepare my coding environment", "prepare my environment")) or clean.startswith("plan "):
        return IntentResult(
            intent=Intent.PLANNING,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.PLANNING.value, "confidence": 1.0, "fast_type": "planning_fast"},
        )

    # 10H. Screen Analysis (<1ms Fast Path)
    screen_pat = re.compile(
        r"\b(?:what\s+is\s+in|what\s+do\s+you\s+see\s+in|analy[sz]e|inspect|read|check)\s+(?:this\s+|the\s+)?(?:screenshot|screen|image|picture|photo)\b"
        r"|\b(?:take\s+a\s+screenshot|capture\s+screen|inspect\s+screen)\b",
        re.IGNORECASE,
    )
    if screen_pat.search(clean):
        return IntentResult(
            intent=Intent.SCREEN_ANALYSIS,
            confidence=1.0,
            requires_tools=True,
            requires_confirmation=True,
            raw={"intent": Intent.SCREEN_ANALYSIS.value, "confidence": 1.0, "fast_type": "screen_analysis_regex"},
        )

    # 11. Conversational Acknowledgments & Pleasantries (<1ms Fast Path)
    conversational_short = {
        "thanks", "thank you", "thanks jarvis", "thank you jarvis", "thank you so much",
        "thanks a lot", "great", "great job", "awesome", "cool", "nice", "good", "perfect",
        "got it", "understood", "okay", "ok", "sounds good", "alright", "all right", "sure",
        "noted", "yes", "no", "yep", "nope", "bye", "goodbye", "see you", "talk to you later",
        "well done", "appreciate it", "very good", "excellent"
    }
    if clean in conversational_short:
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "fast_type": "acknowledgment"},
        )

    # 11B. Conceptual Comparison & Definitions (<1ms Fast Path)
    # Questions comparing concepts or asking definitions (e.g. "What is the difference between RAM and ROM?",
    # "Difference between processes and threads", "What is an algorithm?") are pure conversational Q&A.
    diff_pat = re.compile(
        r"^(?:what(?:'s|\s+is)\s+the\s+difference\s+between|difference\s+between|how\s+does\s+.+\s+differ\s+from|compare\s+(?:and\s+contrast\s+)?)\s+(.+)$",
        re.IGNORECASE,
    )
    if diff_pat.match(clean) and not any(k in clean for k in ("git diff", "document", "pdf")):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "fast_type": "conceptual_comparison"},
        )

    # Conceptual technical definitions ("what is ram", "what is rom", "define recursion", "explain recursion")
    concept_pat = re.compile(
        r"^(?:what\s+is|what\s+are|define|explain)\s+(?:the\s+|an?\s+)?(?:ram|rom|cpu|gpu|vram|hardware|firmware|software|cache|register|heap|stack|thread|process|deadlock|mutex|semaphore|recursion|polymorphism|inheritance|encapsulation|algorithm|compiler|interpreter|kernel|operating\s+system|api|rest|websocket|json|xml|binary\s+tree|linked\s+list)(?:\??)$",
        re.IGNORECASE,
    )
    if concept_pat.match(clean):
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "fast_type": "conceptual_definition"},
        )

    # 12. General Conversational & Knowledge Q&A (<1ms Fast Path)
    # Queries containing ZERO tool triggers, OS operations, or file/code actions.
    # Ambiguous commands or requests containing any tool vocabulary bypass this
    # and proceed through validated schema routing.
    _ACTION_OR_TOOL_TRIGGERS = (
        # OS, App Lifecycle & Execution (actionable commands)
        "open ", "launch ", "start ", "close ", "quit ", "kill ", "terminate ", "shut down",
        "terminal", "powershell", "cmd", "bash", "shell", "pip ", "npm ", "docker",
        # File System (actionable operations only, avoiding false positives on informational queries)
        "delete file", "remove file", "erase file", "wipe file", "create file", "save file", "write file",
        "folder", "directory", "dir ",
        ".txt", ".py", ".json", ".csv", ".md", ".js", ".ts", ".html", ".css", ".exe", ".sh",
        "c:\\", "d:\\", "c:/", "d:/",
        # Git & GitHub
        "git status", "git diff", "git commit", "git push", "git pull", "git branch", "git log", "git merge",
        # Screen & Vision
        "take screenshot", "capture screen", "screenshot", "screen", "active window",
        # Hardware & System Health (actionable metric queries)
        "cpu usage", "ram usage", "memory usage", "gpu usage", "vram usage", "system vitals", "hardware vitals", "system status",
        "free memory", "available memory", "kill process", "list processes", "running processes",
        # Security & Disk Maintenance
        "scan virus", "scan malware", "security scan", "clean junk", "clean temporary",
        # Web Search & Reminders
        "web search", "google search", "search online", "remind me", "set reminder", "set timer",
        # Code tasks & Debugging (active code actions, not plain conceptual queries)
        "write code", "code me", "implement", "create function", "write a function", "write function",
        "write script", "write a script", "write program", "write a program",
        "debug this", "fix this bug", "debug error", "fix the error", "fix code", "traceback:",
        # Study workflows
        "start quiz", "take exam", "mock interview", "dsa problem"
    )

    clean_words = set(re.findall(r'\b[a-z0-9_\-\./\\]+\b', clean))
    has_tool_trigger = any(
        t in clean_words or (len(t) > 3 and t in clean)
        for t in _ACTION_OR_TOOL_TRIGGERS
    )
    if not has_tool_trigger and (clean.startswith(("run ", "execute ")) or re.search(r'\b(?:run|execute)\s+(?:a\s+)?(?:terminal|command|script|shell|pytest|npm|python|pip)\b', clean)):
        has_tool_trigger = True

    if not has_tool_trigger:
        qa_starters = (
            "what is ", "what are ", "what was ", "what were ", "what does ",
            "what's ", "whats ", "what would ", "what happens ", "what happened ",
            "who is ", "who was ", "who were ", "who's ", "whos ",
            "why is ", "why are ", "why do ", "why does ", "why did ", "why would ", "why's ",
            "how does ", "how do ", "how did ", "how can ", "how to ", "how is ", "how would ", "how's ",
            "when is ", "when was ", "when did ", "when will ",
            "where is ", "where was ", "where are ", "where's ",
            "explain ", "tell me about ", "tell me more", "tell me ", "describe ", "define ",
            "what do you think", "how do you feel", "tell me a fact", "tell me something",
            "can you explain", "could you explain", "can you tell me", "could you tell me",
            "can you optimize", "could you optimize", "can you improve", "can you simplify",
            "we talked about", "as we discussed", "remember when",
            "do you remember", "did we ", "do we ", "what tech ", "let's continue", "lets continue",
        )
        qa_extended = re.compile(
            r"^(?:"
            r"what(?:'s|\s+is|\s+are|\s+was|\s+were|\s+does|\s+do|\s+did|\s+can|\s+happens?|\s+would\s+happen)"
            r"|what\s+(?:[a-z0-9_-]+\s+){1,3}(?:is|are|was|were|do|does|did|have|has|can|should|would|will|use|uses)"
            r"|who(?:'s|\s+is|\s+was|\s+were)"
            r"|why(?:'s|\s+is|\s+are|\s+do|\s+does|\s+did|\s+would|\s+should)"
            r"|how(?:'s|\s+is|\s+are|\s+do|\s+does|\s+did|\s+can|\s+to|\s+would|\s+should)"
            r"|when(?:'s|\s+is|\s+was|\s+did|\s+will)"
            r"|where(?:'s|\s+is|\s+was|\s+are|\s+were)"
            r"|tell\s+me\s+(?:more|about|something|a\s+fact)?"
            r"|(?:can|could|would)\s+you\s+(?:explain|tell|clarify|optimize|improve|simplify|describe|elaborate)"
            r"|optimize\s+(?:this|it)"
            r"|(?:do|did)\s+you\s+(?:remember|recall|know)"
            r"|let\'?s\s+(?:continue|proceed|keep\s+going)"
            r")\b",
            re.IGNORECASE,
        )
        if clean.startswith(qa_starters) or qa_extended.match(clean) or re.match(r'^(?:what|who|why|how|when|where)\s+(?:is|are|was|were|do|does|did|can)\s+', clean):
            return IntentResult(
                intent=Intent.GENERAL_CHAT,
                confidence=1.0,
                requires_tools=False,
                requires_confirmation=False,
                raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 1.0, "fast_type": "conversational_qa"},
            )

    # 13. Deterministic Reminder & Timer Pattern (<1ms Fast Path - Phase 4 Task 3)
    if re.search(
        r"\b(?:remind(?:\s+me)?(?:\s+to|\s+at|\s+in|\s+tomorrow)?|"
        r"set\s+(?:a\s+)?reminder|create\s+(?:a\s+)?reminder|"
        r"snooze(?:\s+for\s+\d+\s*(?:minutes?|mins?|hours?|hrs?))?|"
        r"dismiss(?:\s+(?:that|reminder|timer|it|all))?|"
        r"set\s+(?:a\s+)?timer|create\s+(?:a\s+)?timer|timer\s+for|"
        r"cancel\s+(?:the\s+)?timer|stop\s+(?:the\s+)?timer)\b",
        clean,
        re.IGNORECASE,
    ):
        if not any(k in clean for k in ("clear", "delete", "list", "show")) or "timer" in clean:
            return IntentResult(
                intent=Intent.REMINDER,
                confidence=1.0,
                requires_tools=True,
                requires_confirmation=False,
                raw={"intent": Intent.REMINDER.value, "confidence": 1.0, "fast_type": "reminder_or_timer"},
            )

    # 14. Deterministic Code Generation Pattern (<1ms Fast Path)
    if (
        re.search(r"\b(write|implement|create|code me|give me|generate)\b", clean, re.IGNORECASE)
        and re.search(
            r"\b(a |an )?(function|program|programme|script|algorithm|class|method|subroutine)\b|"
            r"\b(c\+\+|cpp|python|java(?!script)|javascript|\bjs\b|c#|csharp|golang|\bgo\b|rust|ruby|php|typescript|\bts\b|kotlin|swift|html|css|bash|\bsql\b)\b",
            clean, re.IGNORECASE,
        )
        and not re.search(
            r"\b(this file|my code|this code|the error|debug|explain|this bug|"
            r"fix (it|this|my)|why (is|isn't|doesn't)|"
            r"save|run it|run this|run the|execute|test it)\b",
            clean, re.IGNORECASE,
        )
    ):
        return IntentResult(
            intent=Intent.CODE_GENERATION,
            confidence=1.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.CODE_GENERATION.value, "confidence": 1.0, "fast_type": "code_generation"},
        )

    return None


def classify(message: str) -> IntentResult:
    """
    Classify a single user message. Synchronous (matches main.py's
    existing ask_ollama(), which is also sync and run via
    asyncio.to_thread by callers).
    """
    if not message or not message.strip():
        return _fallback_result("empty message")

    # Fast path: deterministic classification for high-confidence intents (<1ms)
    fast = _fast_deterministic_classify(message)
    if fast is not None:
        return fast

    try:
        from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE
        client = get_ollama_client(2.0)

        # Stage B: Ultra-compact JSON classification prompt (<400ms warm) listing all 25 intents
        all_intents_str = ", ".join(i.value for i in Intent)
        compact_system = (
            f"Classify user message into exactly ONE intent: {all_intents_str}.\n"
            "Respond JSON: {\"intent\": \"...\", \"confidence\": 0.9}"
        )

        from app.ai.llm_orchestrator import _chat_call
        response = _chat_call(
            client,
            model=OLLAMA_MODEL,
            messages=[
                {"role": "system", "content": compact_system},
                {"role": "user", "content": message},
            ],
            format="json",
            options=get_ollama_options("classifier"),
            keep_alive=DEFAULT_KEEP_ALIVE,
            think=False,
        )
        from reasoning_sanitizer import strip_reasoning_traces
        raw_content = strip_reasoning_traces(
            response.message.content if hasattr(response, "message") else response.get("message", {}).get("content", "")
        )
        parsed = json.loads(raw_content)

        intent_str = parsed.get("intent", Intent.GENERAL_CHAT.value)
        try:
            intent = Intent(intent_str)
        except ValueError:
            logger.warning(f"[intent] Model returned unknown intent '{intent_str}', falling back to GENERAL_CHAT")
            intent = Intent.GENERAL_CHAT

        confidence = float(parsed.get("confidence", 0.7))
        confidence = max(0.0, min(1.0, confidence))

        requires_tools = intent in _TOOL_INTENTS
        requires_confirmation = intent in {
            Intent.TERMINAL, Intent.FILE_OPERATION, Intent.GIT,
            Intent.APP_LAUNCH, Intent.APP_CLOSE,
        }

        mode = None
        if intent == Intent.CODE_EXPLANATION:
            raw_mode = parsed.get("mode")
            if raw_mode:
                from code_analysis import EXPLANATION_MODES
                candidate = str(raw_mode).upper()
                if candidate in EXPLANATION_MODES:
                    mode = candidate

        return IntentResult(
            intent=intent,
            confidence=confidence,
            requires_tools=requires_tools,
            requires_confirmation=requires_confirmation,
            raw={"intent": intent.value, "confidence": confidence, "mode": mode, "stage_b_fallback": True},
            mode=mode,
        )

    except Exception as e:
        logger.warning(f"[intent] Lightweight classification fallback failed/timed out: {e}")
        # Stage C: Safe fallback to GENERAL_CHAT for conversational/informational questions (FAST execution path)
        return IntentResult(
            intent=Intent.GENERAL_CHAT,
            confidence=0.0,
            requires_tools=False,
            requires_confirmation=False,
            raw={"intent": Intent.GENERAL_CHAT.value, "confidence": 0.0, "execution_path": "FAST", "timeout_fallback": True},
        )


def route_intent(result: IntentResult) -> Intent:
    """
    Decide which subsystem should actually handle this. Right now this
    only knows about GENERAL_CHAT; anything else without a real
    handler behind it falls back to GENERAL_CHAT rather than 404ing or
    pretending to run a feature from a later phase.
    """
    if result.intent in _IMPLEMENTED_INTENTS:
        return result.intent
    intent_val = getattr(result.intent, "value", str(result.intent))
    logger.info(
        f"[intent] '{intent_val}' classified but no subsystem implemented yet — "
        f"routing to GENERAL_CHAT."
    )
    return Intent.GENERAL_CHAT


def is_direct_conversational(text: Optional[str]) -> bool:
    """Returns True if the utterance is purely conversational, a capability check,
    simple arithmetic, a joke, cheering up, singing request, or general conceptual QA
    that should be answered directly by the LLM stream without tool dispatch.

    Single authoritative source of truth for both voice and typed chat pipelines (J.A.R.V.I.S. 2.0).
    """
    if not text or not text.strip():
        return False
    t_clean = text.strip().lower()
    # Explicit tool-touching queries (weather, live search, app actions) never bypass tool evaluation
    if any(k in t_clean for k in ("weather", "forecast", "search", "browse", "google", "open ", "launch ", "start ", "run ", "close ", "quit ", "terminal", "powershell", "cmd", "delete", "remove", "email")):
        return False
    res = classify(text)
    if res.raw and res.raw.get("missing_target"):
        return False
    return res.intent == Intent.GENERAL_CHAT and not res.requires_tools


def classify_structured(message: str) -> IntentResult:
    """Classify intent and attach deterministic StructuredIntent decomposition."""
    res = classify(message)
    if res.structured is None:
        res.structured = analyze_structured_intent(message, res)
    return res
